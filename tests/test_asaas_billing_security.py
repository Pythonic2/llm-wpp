"""Asaas purchase, webhook and entitlement regressions after provider cutover."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from saas.asaas import AsaasClient, AsaasError, reconcile
from saas.billing import company_billing_available, number_capacity
from saas.models import BillingCheckout, BillingCustomer, BillingEvent, Company, Membership


pytestmark = pytest.mark.django_db
CHECKOUT_ID = str(uuid.UUID("88c223a7-99db-47b3-aa0b-0b1b123f6042"))
SUBSCRIPTION_ID = "sub_1234567890"
TOKEN = "local-test-webhook-token-longer-than-32-characters"


@pytest.fixture
def billing_settings(settings):
    settings.DEBUG = True
    settings.ASAAS_API_KEY = "local-sandbox-token"
    settings.ASAAS_WEBHOOK_AUTH_TOKEN = TOKEN
    settings.ASAAS_BASE_URL = "https://api-sandbox.asaas.com/v3"
    settings.GESTTECH_PUBLIC_URL = "https://crm.example.test"
    settings.GESTTECH_FROM_EMAIL = "noreply@example.test"
    settings.EMAIL_HOST_USER = "noreply@example.test"
    settings.EMAIL_HOST_PASSWORD = "local-email-test"
    return settings


def _checkout(tenant_data, *, status=BillingCheckout.Status.PENDING, kind=BillingCheckout.Kind.FIRST_COMPANY):
    return BillingCheckout.objects.create(
        company=tenant_data["company"], user=tenant_data["user"],
        kind=kind, status=status, amount=Decimal("149.90"),
        provider=BillingCheckout.Provider.ASAAS, payment_environment="sandbox",
        asaas_checkout_id=uuid.UUID(CHECKOUT_ID),
    )


def _webhook(client, checkout, token=TOKEN, event_id="evt-security"):
    return client.post(reverse("asaas-webhook"), json.dumps({
        "id": event_id, "event": "CHECKOUT_PAID",
        "checkout": {"id": CHECKOUT_ID, "externalReference": str(checkout.pk), "status": "PAID"},
    }), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=token)


def test_webhook_rejects_wrong_token_without_enqueuing(client, tenant_data, billing_settings):
    checkout = _checkout(tenant_data)
    with patch("saas.tasks.reconcile_asaas_checkout.delay") as task:
        assert _webhook(client, checkout, token="wrong").status_code == 403
    task.assert_not_called()
    assert not BillingEvent.objects.exists()


def test_sandbox_checkout_is_blocked_in_public_production(client, tenant_data, billing_settings):
    billing_settings.DEBUG = False
    assert client.get(reverse("api-public-prices")).json()["checkout_enabled"] is False
    response = client.post(reverse("api-public-signup"), {
        "email": "new@example.test", "password": "SenhaSegura123!",
        "full_name": "Novo Cliente", "company_name": "Empresa Nova",
    })
    assert response.status_code == 503
    assert not BillingCheckout.objects.exists()


def test_webhook_does_not_grant_access_without_matching_confirmed_payment(client, tenant_data, billing_settings):
    checkout = _checkout(tenant_data)
    checkout.company.billing_status = Company.BillingStatus.PENDING
    checkout.company.save(update_fields=["billing_status"])
    with patch.object(AsaasClient, "request", return_value={"data": [], "hasMore": False}), patch(
        "saas.tasks.reconcile_asaas_checkout.delay"
    ):
        assert _webhook(client, checkout).status_code == 200
        with pytest.raises(AsaasError, match="ainda não confirmado"):
            reconcile(checkout.pk, event_type="CHECKOUT_PAID")
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.PENDING
    assert not company_billing_available(checkout.company)


def test_webhook_rejects_mismatched_checkout_reference(client, tenant_data, billing_settings):
    checkout = _checkout(tenant_data)
    body = {"id": "evt-wrong-reference", "event": "CHECKOUT_PAID", "checkout": {
        "id": CHECKOUT_ID, "externalReference": str(uuid.uuid4()), "status": "PAID",
    }}
    with patch("saas.tasks.reconcile_asaas_checkout.delay") as task:
        response = client.post(reverse("asaas-webhook"), json.dumps(body),
                               content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN=TOKEN)
    assert response.status_code == 400
    task.assert_not_called()
    assert not BillingEvent.objects.exists()
    assert checkout.status == BillingCheckout.Status.PENDING


def test_paid_extra_number_is_scoped_to_its_company(tenant_data, billing_settings):
    company = tenant_data["company"]
    other = tenant_data["company_b"]
    company.billing_status = other.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    other.save(update_fields=["billing_status"])
    for target in (company, other):
        BillingCheckout.objects.create(
            company=target, user=tenant_data["user"], kind=BillingCheckout.Kind.FIRST_COMPANY,
            status=BillingCheckout.Status.PAID, amount=Decimal("149.90"),
            payment_environment="sandbox",
        )
    assert number_capacity(company) == number_capacity(other) == 1
    BillingCheckout.objects.create(
        company=company, user=tenant_data["user"], kind=BillingCheckout.Kind.EXTRA_NUMBER,
        status=BillingCheckout.Status.PAID, amount=Decimal("29.90"),
        payment_environment="sandbox",
    )
    assert number_capacity(company) == 2
    assert number_capacity(other) == 1


def test_overdue_subscription_loses_access_after_grace(tenant_data, billing_settings):
    checkout = _checkout(tenant_data, status=BillingCheckout.Status.PAID)
    company = checkout.company
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    checkout.overdue_since = timezone.now() - timedelta(days=8)
    checkout.save(update_fields=["overdue_since"])
    assert not company_billing_available(company)
    checkout.overdue_since = timezone.now() - timedelta(days=6)
    checkout.save(update_fields=["overdue_since"])
    assert company_billing_available(company)


def test_extra_number_purchase_requires_company_owner(client, tenant_data, billing_settings):
    company = tenant_data["company_b"]
    client.force_login(tenant_data["user"])
    with patch.object(AsaasClient, "request") as provider:
        response = client.post(reverse("api-billing-extra-number", kwargs={"company_id": company.pk}),
                               data={}, HTTP_IDEMPOTENCY_KEY="owner-only")
    assert response.status_code == 403
    provider.assert_not_called()


def test_extra_number_idempotency_reuses_asaas_checkout(client, tenant_data, billing_settings):
    owner = tenant_data["user"]
    company = tenant_data["company"]
    owner.email = "owner@example.test"
    owner.save(update_fields=["email"])
    BillingCustomer.objects.create(user=owner, full_name="Owner")
    Membership.objects.filter(user=owner, company=company).update(role=Membership.Role.OWNER)
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    BillingCheckout.objects.create(
        company=company, user=owner, kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PAID, amount=Decimal("149.90"), payment_environment="sandbox",
    )
    client.force_login(owner)
    with patch.object(AsaasClient, "request", return_value={"id": CHECKOUT_ID}) as provider:
        first = client.post(reverse("api-billing-extra-number", kwargs={"company_id": company.pk}),
                            data={}, HTTP_IDEMPOTENCY_KEY="repeat-number")
        second = client.post(reverse("api-billing-extra-number", kwargs={"company_id": company.pk}),
                             data={}, HTTP_IDEMPOTENCY_KEY="repeat-number")
    assert first.status_code == 201, first.json()
    assert second.status_code == 200, second.json()
    assert first.json()["id"] == second.json()["id"]
    provider.assert_called_once()
