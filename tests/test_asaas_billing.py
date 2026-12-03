import json
import uuid
from unittest.mock import patch

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.urls import reverse

from saas.asaas import AsaasClient, AsaasError, provision, reconcile
from saas.billing import BillingProviderError
from saas.models import BillingCheckout, BillingCustomer, BillingEvent, Company


pytestmark = pytest.mark.django_db
CHECKOUT_ID = "9e6bd29e-6b2c-40ae-b386-8cba0610a245"
SUBSCRIPTION_ID = "sub_1234567890"
WEBHOOK_TOKEN = "local-test-webhook-token-longer-than-32-characters"


@pytest.fixture
def asaas_settings(settings):
    settings.DEBUG = True
    settings.ASAAS_API_KEY = "local-sandbox-token"
    settings.ASAAS_WEBHOOK_AUTH_TOKEN = WEBHOOK_TOKEN
    settings.ASAAS_BASE_URL = "https://api-sandbox.asaas.com/v3"
    settings.GESTTECH_PUBLIC_URL = "https://crm.example.test"
    settings.GESTTECH_FROM_EMAIL = "noreply@example.test"
    settings.EMAIL_HOST_USER = "noreply@example.test"
    settings.EMAIL_HOST_PASSWORD = "local-email-test"
    return settings


def _signup(client):
    return client.post(reverse("api-public-signup"), {
        "email": "cliente@example.test", "password": "SenhaSegura123!",
        "company_name": "Empresa Cliente", "full_name": "Cliente Teste",
    })


def _event(client, checkout, *, event_id="evt_1", token=WEBHOOK_TOKEN, event="CHECKOUT_PAID"):
    return client.post(reverse("asaas-webhook"), json.dumps({
        "id": event_id, "event": event,
        "checkout": {"id": CHECKOUT_ID, "externalReference": str(checkout.pk),
                     "status": "PAID" if event == "CHECKOUT_PAID" else "CANCELED"},
    }), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=token)


def test_asaas_checkout_and_verified_webhook_activate_only_after_provider_payment(client, asaas_settings):
    approved = False
    calls = []

    def provider(_self, method, path, *, json=None, params=None):
        calls.append((method, path))
        if (method, path) == ("POST", "/checkouts"):
            assert json["externalReference"]
            assert json["chargeTypes"] == ["RECURRENT"]
            assert json["subscription"]["cycle"] == "MONTHLY"
            assert json["items"][0]["value"] == 149.90
            return {"id": CHECKOUT_ID}
        if (method, path) == ("GET", "/payments"):
            if params.get("subscription"):
                assert params["subscription"] == SUBSCRIPTION_ID
            return {"data": ([{"id": "pay_1", "checkoutSession": CHECKOUT_ID,
                              "subscription": SUBSCRIPTION_ID, "customer": "cus_1",
                              "value": "149.90", "status": "CONFIRMED", "dueDate": "2026-12-03"}]
                             if approved else []), "hasMore": False}
        if (method, path) == ("GET", f"/subscriptions/{SUBSCRIPTION_ID}"):
            return {"id": SUBSCRIPTION_ID, "customer": "cus_1", "cycle": "MONTHLY",
                    "value": "149.90", "status": "ACTIVE"}
        raise AssertionError((method, path))

    with patch.object(AsaasClient, "request", provider), patch("saas.tasks.reconcile_asaas_checkout.delay") as queued:
        assert client.get(reverse("api-public-prices")).json()["provider_name"] == "Asaas"
        response = _signup(client)
        assert response.status_code == 201, response.json()
        checkout = BillingCheckout.objects.get(pk=response.json()["id"])
        assert checkout.provider == BillingCheckout.Provider.ASAAS
        assert checkout.checkout_url.startswith("https://sandbox.asaas.com/checkoutSession/show?id=")
        assert checkout.status == BillingCheckout.Status.PENDING
        assert _event(client, checkout, token="bad-token").status_code == 403
        assert _event(client, checkout).status_code == 200
        queued.assert_called_with(str(checkout.pk), "CHECKOUT_PAID")
        with pytest.raises(AsaasError, match="ainda não confirmado"):
            reconcile(checkout.pk, event_type="CHECKOUT_PAID")
        checkout.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PENDING
        approved = True
        assert _event(client, checkout).status_code == 200
        reconcile(checkout.pk, event_type="CHECKOUT_PAID")
        checkout.refresh_from_db()
        checkout.company.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PAID
        assert checkout.company.billing_status == Company.BillingStatus.ACTIVE
        assert checkout.asaas_subscription_id == SUBSCRIPTION_ID
        assert _event(client, checkout).status_code == 200
        assert BillingEvent.objects.filter(event_id="asaas:evt_1").count() == 1
        assert calls.count(("POST", "/checkouts")) == 1


def test_admin_superuser_can_delete_billing_dependents_after_external_billing_closes(client, tenant_data):
    user = get_user_model().objects.create_superuser("root-billing", password="test")
    request = RequestFactory().get("/admin/")
    request.user = user
    company_admin = admin.site._registry[Company]
    assert "delete_selected" in company_admin.get_actions(request)
    checkout = BillingCheckout.objects.create(
        company=tenant_data["company"], user=user, kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PENDING, amount="149.90", provider=BillingCheckout.Provider.ASAAS,
        asaas_checkout_id=uuid.uuid4(),
    )
    assert not company_admin.has_delete_permission(request, tenant_data["company"])
    assert not admin.site._registry[BillingCheckout].has_delete_permission(request, checkout)
    customer = BillingCustomer.objects.create(user=user, full_name="Root")
    event = BillingEvent.objects.create(event_id="asaas:admin-test", event_type="CHECKOUT_CREATED", checkout=checkout)
    assert not admin.site._registry[BillingCustomer].has_delete_permission(request, customer)
    assert not admin.site._registry[BillingEvent].has_delete_permission(request, event)
    client.force_login(user)
    checkout_delete = reverse("admin:saas_billingcheckout_delete", args=[checkout.pk])
    assert client.get(checkout_delete).status_code == 403
    with patch.object(company_admin, "message_user"):
        company_admin.delete_queryset(request, Company.objects.filter(pk=tenant_data["company"].pk))
    assert Company.objects.filter(pk=tenant_data["company"].pk).exists()
    checkout.status = BillingCheckout.Status.CANCELLED
    checkout.save(update_fields=["status"])
    assert company_admin.has_delete_permission(request, tenant_data["company"])
    assert admin.site._registry[BillingCheckout].has_delete_permission(request, checkout)
    assert admin.site._registry[BillingCustomer].has_delete_permission(request, customer)
    assert admin.site._registry[BillingEvent].has_delete_permission(request, event)
    assert client.get(checkout_delete).status_code == 200
    deleted, counts, _, protected = company_admin.get_deleted_objects([tenant_data["company"]], request)
    assert not protected
    assert counts
    assert deleted
    company_admin.delete_queryset(request, Company.objects.filter(pk=tenant_data["company"].pk))
    assert not Company.objects.filter(pk=tenant_data["company"].pk).exists()
    assert not BillingCheckout.objects.filter(pk=checkout.pk).exists()
    assert not BillingEvent.objects.filter(pk=event.pk).exists()


def test_existing_asaas_subscription_keeps_access_while_new_number_uses_asaas(client, asaas_settings, tenant_data):
    from saas.models import Membership

    asaas_settings.ASAAS_BASE_URL = "https://api.asaas.com/v3"
    asaas_settings.ASAAS_ALLOW_PRODUCTION = True
    asaas_settings.ASAAS_API_KEY = "$aact_prod_local_test"
    company = tenant_data["company"]
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    owner = tenant_data["user"]
    owner.email = "owner@example.test"
    owner.save(update_fields=["email"])
    Membership.objects.filter(company=company, user=owner).update(role=Membership.Role.OWNER)
    BillingCustomer.objects.create(user=owner, full_name="Owner")
    BillingCheckout.objects.create(
        company=company, user=owner, kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PAID, amount="149.90",
        provider=BillingCheckout.Provider.ASAAS, payment_environment="production",
    )
    client.force_login(owner)
    with patch.object(AsaasClient, "request", return_value={"id": CHECKOUT_ID}) as provider:
        response = client.post(reverse("api-billing-extra-number", kwargs={"company_id": company.pk}),
                               data={}, HTTP_IDEMPOTENCY_KEY="new-number-asaas")
    assert response.status_code == 201, response.json()
    new_checkout = BillingCheckout.objects.get(pk=response.json()["id"])
    assert new_checkout.provider == BillingCheckout.Provider.ASAAS
    assert new_checkout.payment_environment == "production"
    assert new_checkout.checkout_url.startswith("https://asaas.com/")
    provider.assert_called_once()


def test_missing_asaas_key_fails_checkout_without_starting_external_attempt(asaas_settings, tenant_data):
    asaas_settings.ASAAS_API_KEY = ""
    checkout = BillingCheckout.objects.create(
        company=tenant_data["company"], user=tenant_data["user"],
        kind=BillingCheckout.Kind.FIRST_COMPANY, amount="149.90",
        provider=BillingCheckout.Provider.ASAAS, payment_environment="sandbox",
    )
    with pytest.raises(BillingProviderError, match="não configurada"):
        provision(checkout)
    checkout.refresh_from_db()
    assert checkout.checkout_started_at is None
    assert checkout.asaas_checkout_id is None
