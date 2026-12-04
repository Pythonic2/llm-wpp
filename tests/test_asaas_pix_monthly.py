"""Pix mensal: cobrança externa não libera acesso antes da confirmação independente."""

import json
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.urls import reverse

from saas.asaas import AsaasClient, AsaasError, reconcile
from saas.billing_api import BillingSignupInput
from saas.models import BillingCheckout, Company


pytestmark = pytest.mark.django_db
SUBSCRIPTION_ID = "sub_pix123456"
CUSTOMER_ID = "cus_pix123456"
INVOICE = "https://sandbox.asaas.com/i/123456789"
RENEWAL_INVOICE = "https://sandbox.asaas.com/i/987654321"


@pytest.fixture
def pix_settings(settings):
    cache.clear()
    settings.DEBUG = True
    settings.ASAAS_API_KEY = "local-sandbox-token"
    settings.ASAAS_WEBHOOK_AUTH_TOKEN = "local-test-webhook-token-longer-than-32-characters"
    settings.ASAAS_BASE_URL = "https://api-sandbox.asaas.com/v3"
    settings.GESTTECH_PUBLIC_URL = "https://crm.example.test"
    settings.GESTTECH_FROM_EMAIL = "noreply@example.test"
    settings.EMAIL_HOST_USER = "noreply@example.test"
    settings.EMAIL_HOST_PASSWORD = "local-email-test"
    return settings


def _signup(client, tax_id="529.982.247-25"):
    return client.post(reverse("api-public-signup"), {
        "email": "pix@example.test", "password": "SenhaSegura123!",
        "company_name": "Empresa Pix", "full_name": "Cliente Pix",
        "payment_method": "pix", "tax_id": tax_id,
    })


def _subscription(checkout, status="ACTIVE"):
    return {"id": SUBSCRIPTION_ID, "customer": CUSTOMER_ID, "billingType": "PIX",
            "cycle": "MONTHLY", "value": str(checkout.amount), "status": status,
            "externalReference": str(checkout.pk)}


def _payment(checkout, status="PENDING", **changes):
    return {"id": "pay_pix123", "subscription": SUBSCRIPTION_ID, "customer": CUSTOMER_ID,
            "billingType": "PIX", "value": str(checkout.amount), "status": status,
            "dueDate": "2026-12-03", "invoiceUrl": INVOICE, **changes}


@pytest.mark.parametrize("tax_id", ["", "123.456.789-00", "00.000.000/0000-00"])
def test_invalid_tax_id_rejected_before_external_calls(client, pix_settings, tax_id):
    with patch.object(AsaasClient, "request") as provider:
        response = _signup(client, tax_id)
    assert response.status_code == 400
    provider.assert_not_called()
    assert not BillingCheckout.objects.exists()


def test_card_still_default_without_tax_id(pix_settings):
    serializer = BillingSignupInput(data={"email": "card@example.test", "password": "SenhaSegura123!",
                                          "company_name": "Cartão", "full_name": "Titular"})
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["payment_method"] == "credit_card"


def test_pix_subscription_awaits_verified_payment_and_keeps_manual_mode(client, pix_settings):
    checkout = None
    paid = False
    renewal = False
    calls = []

    def provider(_self, method, path, *, json=None, params=None):
        calls.append((method, path))
        if (method, path) == ("POST", "/customers"):
            assert json["cpfCnpj"] == "52998224725"
            return {"id": CUSTOMER_ID}
        if (method, path) == ("POST", "/subscriptions"):
            assert json["billingType"] == "PIX"
            assert json["cycle"] == "MONTHLY"
            assert json["pixAutomaticAuthorizationMode"] == "DISABLED"
            assert json["customer"] == CUSTOMER_ID
            assert json["callback"]["autoRedirect"] is True
            assert json["callback"]["successUrl"].startswith("https://crm.example.test/checkout/status?token=")
            return {"id": SUBSCRIPTION_ID, **json}
        if (method, path) == ("GET", f"/subscriptions/{SUBSCRIPTION_ID}"):
            return _subscription(checkout)
        if (method, path) == ("GET", "/payments"):
            assert params["subscription"] == SUBSCRIPTION_ID
            rows = [_payment(checkout, "RECEIVED" if paid else "PENDING")]
            if renewal:
                rows.append(_payment(checkout, "PENDING", id="pay_pix_next", dueDate="2027-01-03", invoiceUrl=RENEWAL_INVOICE))
            return {"data": rows, "hasMore": False}
        raise AssertionError((method, path))

    # The initial Asaas response is followed by a reconciliation; the DB lookup supplies the checkout.
    def provider_with_checkout(self, method, path, *, json=None, params=None):
        nonlocal checkout
        if method == "GET" and checkout is None:
            checkout = BillingCheckout.objects.get(asaas_subscription_id=SUBSCRIPTION_ID)
        return provider(self, method, path, json=json, params=params)

    with patch.object(AsaasClient, "request", provider_with_checkout):
        response = _signup(client)
        assert response.status_code == 201, response.json()
        checkout = BillingCheckout.objects.get(pk=response.json()["id"])
        assert checkout.payment_method == "pix"
        assert checkout.status == BillingCheckout.Status.PENDING
        assert checkout.checkout_url == INVOICE
        checkout.company.refresh_from_db()
        assert checkout.company.billing_status == Company.BillingStatus.PENDING
        paid = True
        reconcile(checkout.pk, event_type="PAYMENT_RECEIVED")
        checkout.refresh_from_db()
        checkout.company.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PAID
        assert checkout.company.billing_status == Company.BillingStatus.ACTIVE
        assert checkout.checkout_url == ""
        renewal = True
        reconcile(checkout.pk, event_type="PAYMENT_CREATED")
        checkout.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PAID
        assert checkout.checkout_url == RENEWAL_INVOICE
        checkout.user.is_active = True  # Owner has also completed email verification.
        checkout.user.save(update_fields=["is_active"])
        client.force_login(checkout.user)
        listed = client.get(reverse("api-billing-subscriptions"))
        assert listed.status_code == 200
        assert listed.json()[0]["payment_url"] == RENEWAL_INVOICE
    assert calls.count(("POST", "/customers")) == 1
    assert calls.count(("POST", "/subscriptions")) == 1


def test_pix_webhook_cannot_activate_with_mismatched_payment(client, pix_settings):
    def create(_self, method, path, *, json=None, params=None):
        if path == "/customers":
            return {"id": CUSTOMER_ID}
        if path == "/subscriptions":
            return {"id": SUBSCRIPTION_ID, **json}
        raise AsaasError("temporário")

    with patch.object(AsaasClient, "request", create), patch("saas.tasks.reconcile_asaas_checkout.apply_async") as deferred:
        response = _signup(client)
    assert response.status_code == 201
    checkout = BillingCheckout.objects.get(pk=response.json()["id"])
    deferred.assert_called_once_with(args=[str(checkout.pk)], countdown=30)
    body = {"id": "evt_pix_mismatch", "event": "PAYMENT_RECEIVED",
            "payment": {"subscription": SUBSCRIPTION_ID}}
    with patch("saas.tasks.reconcile_asaas_checkout.delay") as task:
        received = client.post(reverse("asaas-webhook"), json.dumps(body), content_type="application/json",
                               HTTP_ASAAS_ACCESS_TOKEN=pix_settings.ASAAS_WEBHOOK_AUTH_TOKEN)
    assert received.status_code == 200
    task.assert_called_once_with(str(checkout.pk), "PAYMENT_RECEIVED")

    def provider(_self, method, path, *, json=None, params=None):
        if path.startswith("/subscriptions/"):
            return _subscription(checkout)
        return {"data": [_payment(checkout, "RECEIVED", customer="cus_other")], "hasMore": False}

    with patch.object(AsaasClient, "request", provider):
        with pytest.raises(AsaasError, match="divergentes"):
            reconcile(checkout.pk, event_type="PAYMENT_RECEIVED")
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.PENDING
