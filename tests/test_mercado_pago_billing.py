import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from saas.models import BillingCheckout, BillingCustomer, BillingEvent, Company, Membership, WhatsAppNumber
from saas.billing import assert_number_capacity, company_billing_available, number_billing_available, number_capacity, unit_number_capacity
from saas.mercado_pago import MercadoPagoClient, reconcile


pytestmark = pytest.mark.django_db
SUBSCRIPTION_ID = "2c938084726fca480172750000000001"
WEBHOOK_SECRET = "local-webhook-secret"


@pytest.fixture
def mp_settings(settings):
    settings.DEBUG = True
    settings.MERCADO_PAGO_MODE = "test"
    settings.MERCADO_PAGO_ACCESS_TOKEN = "local-test-token"
    settings.MERCADO_PAGO_WEBHOOK_SECRET = WEBHOOK_SECRET
    settings.GESTTECH_PUBLIC_URL = "https://crm.example.test"
    settings.GESTTECH_FROM_EMAIL = "noreply@example.test"
    settings.EMAIL_HOST_USER = "noreply@example.test"
    settings.EMAIL_HOST_PASSWORD = "local-email-test"
    return settings


def signup_data():
    return {
        "email": "maria@example.test", "password": "SenhaSegura123!", "company_name": "Empresa Maria",
        "full_name": "Maria da Silva",
    }


def signed_webhook(client, subscription_id, *, request_id="event-1", topic="subscription_preapproval", secret=WEBHOOK_SECRET):
    ts = int(timezone.now().timestamp())
    manifest = f"id:{subscription_id.lower()};request-id:{request_id};ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return client.post(
        f"/pag?data.id={subscription_id}",
        json.dumps({"type": topic, "data": {"id": subscription_id}}),
        content_type="application/json",
        HTTP_X_REQUEST_ID=request_id, HTTP_X_SIGNATURE=f"ts={ts},v1={digest}",
    )


def test_new_mp_plan_and_signup_are_pending_until_approved_payment(client, mp_settings):
    prices = client.get(reverse("api-public-prices")).json()
    assert prices == {
        "first_company_price": "149.90", "extra_company_price": "89.90", "extra_number_price": "29.90", "included_numbers": 1,
        "provider_name": "Mercado Pago", "test_mode": True,
        "checkout_enabled": True,
    }
    calls = []
    approved = False

    def provider(_self, method, path, *, json=None, params=None):
        calls.append((method, path, json))
        if method == "POST" and path == "/preapproval":
            assert json["auto_recurring"]["transaction_amount"] == 149.90
            assert json["auto_recurring"]["currency_id"] == "BRL"
            assert json["status"] == "pending"
            return {"id": SUBSCRIPTION_ID, "init_point": f"https://www.mercadopago.com.br/subscriptions/checkout?preapproval_id={SUBSCRIPTION_ID}"}
        if method == "GET" and path == f"/preapproval/{SUBSCRIPTION_ID}":
            return {
                "id": SUBSCRIPTION_ID, "external_reference": str(checkout.pk),
                "payer_email": "maria@example.test", "status": "authorized",
                "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": 149.90, "currency_id": "BRL"},
            }
        if method == "GET" and path == "/authorized_payments/search":
            return {"results": [{"id": 1, "preapproval_id": SUBSCRIPTION_ID,
                                 "currency_id": "BRL", "transaction_amount": "149.90",
                                 "status": "processed", "payment": {"id": 123, "status": "approved"}}] if approved else [],
                    "paging": {"total": 1 if approved else 0}}
        if method == "GET" and path == "/v1/payments/123":
            return {"id": 123, "status": "approved", "transaction_amount": 149.90,
                    "date_approved": datetime.now(dt_timezone.utc).isoformat()}
        raise AssertionError((method, path))

    with patch.object(MercadoPagoClient, "request", provider):
        minimal_signup = {key: value for key, value in signup_data().items()
                          if key in {"email", "password", "company_name", "full_name"}}
        response = client.post(reverse("api-public-signup"), minimal_signup)
        assert response.status_code == 201, response.json()
        checkout = BillingCheckout.objects.get(pk=response.json()["id"])
        assert checkout.provider == BillingCheckout.Provider.MERCADO_PAGO
        assert checkout.amount == Decimal("149.90")
        assert checkout.company.plan.version == 3
        assert checkout.company.plan.included_whatsapp_numbers == 1
        assert checkout.company.business_units.count() == 1
        assert checkout.user.billing_customer.full_name == "Maria da Silva"
        assert checkout.status == BillingCheckout.Status.PENDING
        assert not checkout.user.is_active
        retry = client.post(reverse("api-public-signup"), minimal_signup)
        assert retry.status_code == 200
        assert retry.json()["id"] == str(checkout.pk)
        assert signed_webhook(client, SUBSCRIPTION_ID).status_code == 200
        checkout.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PENDING
        approved = True
        assert signed_webhook(client, SUBSCRIPTION_ID, request_id="event-2").status_code == 200
        checkout.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PAID
        checkout.company.refresh_from_db()
        assert checkout.company.billing_status == Company.BillingStatus.ACTIVE
        assert not checkout.user.is_active  # still awaits email verification
        assert signed_webhook(client, SUBSCRIPTION_ID, request_id="event-2").status_code == 200
        assert BillingEvent.objects.filter(event_id="mp:subscription_preapproval:event-2").count() == 1
        assert len([item for item in calls if item[:2] == ("POST", "/preapproval")]) == 1


def test_mp_webhook_rejects_bad_signature_and_does_not_call_provider(client, mp_settings):
    with patch.object(MercadoPagoClient, "request") as request:
        response = signed_webhook(client, SUBSCRIPTION_ID, secret="wrong-secret")
    assert response.status_code == 403
    request.assert_not_called()


def test_mp_test_credentials_cannot_open_public_signup_by_default(client, mp_settings):
    mp_settings.DEBUG = False
    mp_settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = False
    assert client.get(reverse("api-public-prices")).json()["checkout_enabled"] is False
    response = client.post(reverse("api-public-signup"), signup_data())
    assert response.status_code == 503
    assert not get_user_model().objects.filter(email="maria@example.test").exists()


def test_mp_test_payment_does_not_grant_public_access(client, mp_settings):
    mp_settings.DEBUG = False
    mp_settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = False
    user = get_user_model().objects.create_user("buyer", password="test", email="buyer@example.test")
    company = Company.objects.create(name="Buyer", slug="buyer-mp-sandbox", billing_status=Company.BillingStatus.ACTIVE)
    BillingCheckout.objects.create(
        user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
        provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="sandbox",
        amount=Decimal("149.90"), status=BillingCheckout.Status.PAID,
    )
    assert not company_billing_available(company)


def test_mp_webhook_never_trusts_mismatched_subscription(client, mp_settings):
    user = get_user_model().objects.create_user("buyer", password="test", email="buyer@example.test")
    company = Company.objects.create(name="Buyer", slug="buyer-mp")
    checkout = BillingCheckout.objects.create(
        user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
        provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="sandbox",
        amount=Decimal("149.90"), mercado_pago_subscription_id=SUBSCRIPTION_ID,
    )
    with patch.object(MercadoPagoClient, "request", return_value={
        "id": SUBSCRIPTION_ID, "external_reference": str(checkout.pk),
        "payer_email": "attacker@example.test", "status": "authorized",
        "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": 149.90, "currency_id": "BRL"},
    }):
        assert signed_webhook(client, SUBSCRIPTION_ID).status_code == 400
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.PENDING
    assert not BillingEvent.objects.exists()


def test_mp_cancel_stops_renewal_and_preserves_paid_period(client, mp_settings):
    user = get_user_model().objects.create_user("buyer", password="test", email="buyer@example.test")
    company = Company.objects.create(name="Buyer", slug="buyer-mp-cancel", billing_status=Company.BillingStatus.ACTIVE)
    Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
    checkout = BillingCheckout.objects.create(
        user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
        provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="sandbox",
        amount=Decimal("149.90"), status=BillingCheckout.Status.PAID,
        mercado_pago_subscription_id=SUBSCRIPTION_ID,
    )

    def provider(_self, method, path, *, json=None, params=None):
        if method == "GET" and path == f"/preapproval/{SUBSCRIPTION_ID}":
            return {"id": SUBSCRIPTION_ID, "external_reference": str(checkout.pk),
                    "payer_email": user.email, "status": "authorized",
                    "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": 149.90, "currency_id": "BRL"}}
        if method == "GET" and path == "/authorized_payments/search":
            return {"results": [{"preapproval_id": SUBSCRIPTION_ID, "status": "approved", "payment_id": 123}], "paging": {"total": 1}}
        if method == "GET" and path == "/v1/payments/123":
            return {"id": 123, "status": "approved", "transaction_amount": 149.90,
                    "date_approved": datetime.now(dt_timezone.utc).isoformat()}
        if method == "PUT" and path == f"/preapproval/{SUBSCRIPTION_ID}":
            assert json == {"status": "canceled"}
            return {"id": SUBSCRIPTION_ID, "status": "canceled"}
        raise AssertionError((method, path))

    client.force_login(user)
    with patch.object(MercadoPagoClient, "request", provider):
        response = client.post(reverse("api-billing-subscription-cancel", args=[checkout.pk]))
    assert response.status_code == 200, response.json()
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.REVOKED
    assert checkout.cancel_confirmed_at is not None
    assert checkout.cancel_access_until > timezone.now()


def test_mp_extra_company_includes_number_and_retires_single_resource_checkouts(client, mp_settings):
    user = get_user_model().objects.create_user("owner", password="test", email="owner@example.test")
    company = Company.objects.create(name="Original", slug=f"original-{uuid.uuid4().hex[:8]}")
    Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
    client.force_login(user)
    ids = iter(["2c938084726fca480172750000000011"])
    with patch.object(MercadoPagoClient, "request", side_effect=lambda method, path, **kw: {
        "id": next(ids), "init_point": "https://www.mercadopago.com.br/subscriptions/checkout",
    }) as provider:
        extra = client.post(reverse("api-billing-extra-company"), json.dumps({
            "company_name": "Outro negócio", "billing_profile": {"full_name": "Cliente existente"},
        }), content_type="application/json", HTTP_IDEMPOTENCY_KEY="company-1")
        assert extra.status_code == 201, extra.json()
        checkout = BillingCheckout.objects.get(pk=extra.json()["id"])
        assert checkout.amount == Decimal("89.90")
        assert checkout.company.plan.version == 3
        assert checkout.company.plan.included_whatsapp_numbers == 1
        assert client.post(f"/api/v1/companies/{checkout.company_id}/billing/extra-unit/", {}).status_code == 404
        other = get_user_model().objects.create_user("other", password="test", email="other@example.test")
        client.force_login(other)
        denied = client.post(reverse("api-billing-extra-company"), {"company_name": "Sem acesso"}, HTTP_IDEMPOTENCY_KEY="company-2")
        assert denied.status_code == 403
        assert provider.call_count == 1


def test_unpaid_extra_company_is_hidden_from_superuser_until_payment(client, mp_settings, settings):
    settings.MERCADO_PAGO_MODE = "production"
    settings.MERCADO_PAGO_ALLOW_PRODUCTION = True
    owner = get_user_model().objects.create_superuser("billing-admin", password="test", email="admin@example.test")
    BillingCustomer.objects.create(user=owner, full_name="Administrador")
    existing = Company.objects.create(name="Existente", slug=f"existing-{uuid.uuid4().hex[:8]}")
    pending = Company.objects.create(
        name="Aguardando pagamento", slug=f"pending-{uuid.uuid4().hex[:8]}",
        billing_status=Company.BillingStatus.PENDING,
    )
    Membership.objects.create(user=owner, company=pending, role=Membership.Role.OWNER)
    checkout = BillingCheckout.objects.create(
        user=owner, company=pending, kind=BillingCheckout.Kind.EXTRA_COMPANY,
        amount=Decimal("89.90"), status=BillingCheckout.Status.PENDING,
        payment_environment="production",
    )
    client.force_login(owner)

    for response in (client.get(reverse("api-me")), client.get(reverse("api-companies"))):
        companies = response.json()["companies"] if isinstance(response.json(), dict) else response.json()
        assert str(existing.pk) in {item["id"] for item in companies}
        assert str(pending.pk) not in {item["id"] for item in companies}
    assert client.get(reverse("api-company", args=[pending.pk])).status_code == 404
    assert client.get(reverse("api-whatsapp-numbers", args=[pending.pk])).status_code == 404
    assert client.post(reverse("api-whatsapp-numbers", args=[pending.pk]), {}).status_code == 404
    status_response = client.get(reverse("api-public-checkout-status", args=[checkout.status_token]))
    assert status_response.status_code == 200
    assert status_response.json()["status"] == BillingCheckout.Status.PENDING

    client.logout()
    login_response = client.post(reverse("api-login"), {"username": owner.username, "password": "test"})
    assert login_response.status_code == 200
    assert str(pending.pk) not in {item["id"] for item in login_response.json()["companies"]}

    checkout.status = BillingCheckout.Status.PAID
    checkout.paid_at = timezone.now()
    checkout.save(update_fields=["status", "paid_at"])
    pending.billing_status = Company.BillingStatus.ACTIVE
    pending.save(update_fields=["billing_status"])
    assert str(pending.pk) in {item["id"] for item in client.get(reverse("api-me")).json()["companies"]}
    assert client.get(reverse("api-company", args=[pending.pk])).status_code == 200


def test_historical_paid_unit_is_reconciled_once_without_new_sales(client, mp_settings):
    user = get_user_model().objects.create_user("unit-owner", password="test", email="unit-owner@example.test")
    company = Company.objects.create(name="Loja", slug=f"loja-{uuid.uuid4().hex[:8]}", billing_status=Company.BillingStatus.LEGACY)
    Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
    client.force_login(user)
    checkout = None

    def provider(_self, method, path, *, json=None, params=None):
        if method == "GET" and path == f"/preapproval/{SUBSCRIPTION_ID}":
            return {"id": SUBSCRIPTION_ID, "external_reference": str(checkout.pk),
                    "payer_email": user.email, "status": "authorized",
                    "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": "89.90", "currency_id": "BRL"}}
        if method == "GET" and path == "/authorized_payments/search":
            return {"results": [{"preapproval_id": SUBSCRIPTION_ID, "currency_id": "BRL", "transaction_amount": "89.90",
                                 "payment": {"id": 987, "status": "approved"}}], "paging": {"total": 1}}
        if method == "GET" and path == "/v1/payments/987":
            return {"id": 987, "status": "approved", "transaction_amount": "89.90",
                    "date_approved": datetime.now(dt_timezone.utc).isoformat()}
        raise AssertionError((method, path))

    with patch.object(MercadoPagoClient, "request", provider):
        checkout = BillingCheckout.objects.create(user=user, company=company, kind=BillingCheckout.Kind.EXTRA_UNIT,
            status=BillingCheckout.Status.PENDING, amount=Decimal("89.90"), unit_name="Eventos",
            payment_environment="sandbox", mercado_pago_subscription_id=SUBSCRIPTION_ID)
        assert checkout.status == BillingCheckout.Status.PENDING
        assert company.business_units.count() == 1
        assert reconcile(SUBSCRIPTION_ID)
        checkout.refresh_from_db()
        assert checkout.status == BillingCheckout.Status.PAID
        assert checkout.business_unit.name == "Eventos"
        assert company.business_units.count() == 2
        assert reconcile(SUBSCRIPTION_ID)
        assert company.business_units.count() == 2
        company.billing_status = Company.BillingStatus.ACTIVE
        company.save(update_fields=["billing_status"])
        assert unit_number_capacity(checkout.business_unit) == 1
        assert unit_number_capacity(company.business_units.get(is_default=True)) == 1


def test_paid_extra_slot_allows_one_new_number_in_default_unit(mp_settings):
    from rest_framework.exceptions import ValidationError
    user = get_user_model().objects.create_user("slots-owner", password="test", email="slots-owner@example.test")
    company = Company.objects.create(name="Slots", slug=f"slots-{uuid.uuid4().hex[:8]}", billing_status=Company.BillingStatus.ACTIVE)
    default = company.business_units.get(is_default=True)
    extra = company.business_units.create(name="Eventos", slug="eventos")
    BillingCheckout.objects.create(user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
                                   status=BillingCheckout.Status.PAID, amount=Decimal("149.90"), payment_environment="sandbox")
    BillingCheckout.objects.create(user=user, company=company, business_unit=extra,
                                   kind=BillingCheckout.Kind.EXTRA_UNIT, status=BillingCheckout.Status.PAID,
                                   amount=Decimal("89.90"), payment_environment="sandbox")
    WhatsAppNumber.objects.create(company=company, business_unit=default, phone_number_id="slot-default",
                                  display_phone_number="+551100000001")
    with pytest.raises(ValidationError, match="número adicional"):
        assert_number_capacity(company, unit=default)
    with pytest.raises(ValidationError, match="outro segmento"):
        assert_number_capacity(company, unit=extra)
    BillingCheckout.objects.create(user=user, company=company, business_unit=default,
                                   kind=BillingCheckout.Kind.EXTRA_NUMBER, status=BillingCheckout.Status.PAID,
                                   amount=Decimal("29.90"), payment_environment="sandbox")
    assert_number_capacity(company, unit=default)
    WhatsAppNumber.objects.create(company=company, business_unit=default, phone_number_id="slot-paid-extra",
                                  display_phone_number="+551100000003")
    with pytest.raises(ValidationError, match="número adicional"):
        assert_number_capacity(company, unit=default)


def test_extra_number_checkout_requires_owner_and_approved_payment(client, mp_settings):
    from rest_framework.exceptions import ValidationError

    owner = get_user_model().objects.create_user("number-owner", password="test", email="numbers@example.test")
    outsider = get_user_model().objects.create_user("number-outsider", password="test", email="other@example.test")
    company = Company.objects.create(name="Números", slug=f"numbers-{uuid.uuid4().hex[:8]}",
                                     billing_status=Company.BillingStatus.ACTIVE)
    Membership.objects.create(user=owner, company=company, role=Membership.Role.OWNER)
    BillingCustomer.objects.create(user=owner, full_name="Titular")
    BillingCheckout.objects.create(user=owner, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
                                   status=BillingCheckout.Status.PAID, amount=Decimal("149.90"),
                                   payment_environment="sandbox")
    default = company.business_units.get(is_default=True)
    WhatsAppNumber.objects.create(company=company, business_unit=default, phone_number_id="included-number",
                                  display_phone_number="+551100000001")
    url = reverse("api-billing-extra-number", args=[company.pk])
    client.force_login(outsider)
    assert client.post(url, {}, HTTP_IDEMPOTENCY_KEY="other-company").status_code == 403
    assert BillingCheckout.objects.filter(company=company, kind=BillingCheckout.Kind.EXTRA_NUMBER).count() == 0

    client.force_login(owner)
    approved = False
    checkout = None
    provider_posts = []

    def provider(_self, method, path, *, json=None, params=None):
        if method == "POST" and path == "/preapproval":
            provider_posts.append(path)
            assert json["auto_recurring"]["transaction_amount"] == 29.90
            return {"id": SUBSCRIPTION_ID,
                    "init_point": f"https://www.mercadopago.com.br/subscriptions/checkout?preapproval_id={SUBSCRIPTION_ID}"}
        if method == "GET" and path == f"/preapproval/{SUBSCRIPTION_ID}":
            return {"id": SUBSCRIPTION_ID, "external_reference": str(checkout.pk),
                    "payer_email": owner.email, "status": "authorized",
                    "auto_recurring": {"frequency": 1, "frequency_type": "months",
                                       "transaction_amount": 29.90, "currency_id": "BRL"}}
        if method == "GET" and path == "/authorized_payments/search":
            return {"results": [{"preapproval_id": SUBSCRIPTION_ID, "currency_id": "BRL",
                                 "transaction_amount": "29.90", "payment": {"id": 456, "status": "approved"}}] if approved else [],
                    "paging": {"total": int(approved)}}
        if method == "GET" and path == "/v1/payments/456":
            return {"id": 456, "status": "approved", "transaction_amount": "29.90",
                    "date_approved": datetime.now(dt_timezone.utc).isoformat()}
        raise AssertionError((method, path))

    with patch.object(MercadoPagoClient, "request", provider):
        response = client.post(url, {}, HTTP_IDEMPOTENCY_KEY="extra-number-1")
        assert response.status_code == 201, response.json()
        checkout = BillingCheckout.objects.get(pk=response.json()["id"])
        assert checkout.amount == Decimal("29.90")
        assert checkout.company_id == company.pk and checkout.business_unit_id == default.pk
        assert number_capacity(company) == 1
        quota = client.get(reverse("api-billing-quota", args=[company.pk])).json()
        assert quota["extra_number_price"] == "29.90"
        assert quota["paid_extra_numbers"] == 0 and quota["number_capacity"] == 1
        assert quota["can_add_number"] is False
        number_url = reverse("api-whatsapp-numbers", args=[company.pk])
        number_data = {"phone_number_id": "paid-extra-number", "display_phone_number": "+551100000002",
                       "is_active": True, "ai_enabled": True}
        assert client.post(number_url, number_data).status_code == 400
        with pytest.raises(ValidationError, match="número adicional"):
            assert_number_capacity(company, unit=default)
        repeated = client.post(url, {}, HTTP_IDEMPOTENCY_KEY="extra-number-1")
        assert repeated.status_code == 200 and repeated.json()["id"] == str(checkout.pk)
        assert len(provider_posts) == 1
        other_company = Company.objects.create(name="Outro tenant", slug=f"other-tenant-{uuid.uuid4().hex[:8]}")
        Membership.objects.create(user=owner, company=other_company, role=Membership.Role.OWNER)
        cross_company = client.post(reverse("api-billing-extra-number", args=[other_company.pk]), {},
                                    HTTP_IDEMPOTENCY_KEY="extra-number-1")
        assert cross_company.status_code == 400
        assert not BillingCheckout.objects.filter(company=other_company, kind=BillingCheckout.Kind.EXTRA_NUMBER).exists()
        assert signed_webhook(client, SUBSCRIPTION_ID).status_code == 200
        assert number_capacity(company) == 1
        approved = True
        assert signed_webhook(client, SUBSCRIPTION_ID, request_id="number-paid").status_code == 200
        assert number_capacity(company) == 2
        quota = client.get(reverse("api-billing-quota", args=[company.pk])).json()
        assert quota["paid_extra_numbers"] == 1 and quota["number_capacity"] == 2
        assert quota["can_add_number"] is True
        assert_number_capacity(company, unit=default)
        created = client.post(number_url, number_data)
        assert created.status_code == 201, created.json()
        assert created.json()["is_active"] is True
        assert WhatsAppNumber.objects.filter(company=company, is_active=True).count() == 2
        assert client.post(number_url, {"phone_number_id": "third-number", "display_phone_number": "+551100000003",
                                        "is_active": True}).status_code == 400
        detail_url = reverse("api-whatsapp-number", args=[company.pk, created.json()["id"]])
        assert client.patch(detail_url, json.dumps({"is_active": False}), content_type="application/json").status_code == 200
        assert client.get(reverse("api-billing-quota", args=[company.pk])).json()["can_add_number"] is False
        assert client.post(number_url, {"phone_number_id": "inactive-third", "display_phone_number": "+551100000004",
                                        "is_active": False}).status_code == 400
        assert client.patch(detail_url, json.dumps({"is_active": True}), content_type="application/json").status_code == 200
        checkout.status = BillingCheckout.Status.REVOKED
        checkout.save(update_fields=["status"])
        assert not number_billing_available(WhatsAppNumber.objects.get(phone_number_id="paid-extra-number"))
        assert BillingCheckout.objects.filter(company=company, kind=BillingCheckout.Kind.EXTRA_NUMBER).count() == 1


def test_superuser_can_buy_extra_number_for_legacy_company_without_membership(client, mp_settings):
    admin = get_user_model().objects.create_superuser(
        "billing-superuser", "admin@example.test", "test",
    )
    company = Company.objects.create(
        name="Empresa administrada", slug=f"super-number-{uuid.uuid4().hex[:8]}",
        billing_status=Company.BillingStatus.LEGACY,
    )
    BillingCustomer.objects.create(user=admin, full_name="Administrador")
    client.force_login(admin)
    quota = client.get(reverse("api-billing-quota", args=[company.pk]))
    assert quota.status_code == 200
    assert quota.json()["can_purchase"] is True
    with patch.object(MercadoPagoClient, "request", return_value={
        "id": "superuser-extra-number-subscription",
        "init_point": "https://www.mercadopago.com.br/subscriptions/checkout?preapproval_id=superuser-extra-number-subscription",
    }) as provider:
        response = client.post(
            reverse("api-billing-extra-number", args=[company.pk]), {},
            HTTP_IDEMPOTENCY_KEY="superuser-number-1",
        )
    assert response.status_code == 201, response.json()
    checkout = BillingCheckout.objects.get(pk=response.json()["id"])
    assert checkout.status == BillingCheckout.Status.PENDING
    assert provider.call_count == 1
    checkout.status = BillingCheckout.Status.PAID
    checkout.save(update_fields=["status"])
    subscriptions = client.get(reverse("api-billing-subscriptions"))
    assert subscriptions.status_code == 200
    assert str(checkout.pk) in [item["id"] for item in subscriptions.json()]
    with patch("saas.billing_api.cancel_subscription_at_period_end", return_value=checkout) as cancel:
        assert client.post(reverse("api-billing-subscription-cancel", args=[checkout.pk])).status_code == 200
    cancel.assert_called_once_with(checkout)


def test_legacy_numbers_are_preserved_but_new_slots_require_payment(mp_settings):
    from django.apps import apps
    from importlib import import_module
    from rest_framework.exceptions import ValidationError

    owner = get_user_model().objects.create_user("legacy-number-owner", password="test")
    company = Company.objects.create(name="Legada", slug=f"legacy-numbers-{uuid.uuid4().hex[:8]}",
                                     billing_status=Company.BillingStatus.LEGACY)
    unit = company.business_units.get(is_default=True)
    WhatsAppNumber.objects.create(company=company, business_unit=unit, phone_number_id="legacy-active",
                                  display_phone_number="+551100000001")
    WhatsAppNumber.objects.create(company=company, business_unit=unit, phone_number_id="legacy-inactive",
                                  display_phone_number="+551100000002", is_active=False)
    migration = import_module("saas.migrations.0032_legacy_number_allowance")
    class SchemaEditor:
        connection = type("Connection", (), {"alias": "default"})()
    migration.preserve_legacy_numbers(apps, SchemaEditor())
    unit.refresh_from_db()
    assert unit.legacy_number_allowance == 2
    assert number_capacity(company) == 2
    with pytest.raises(ValidationError, match="número adicional"):
        assert_number_capacity(company, unit=unit)
    assert_number_capacity(company, unit=unit,
                           existing_number=WhatsAppNumber.objects.get(phone_number_id="legacy-inactive"))
    WhatsAppNumber.objects.filter(phone_number_id="legacy-inactive").update(is_active=True)
    with pytest.raises(ValidationError, match="número adicional"):
        assert_number_capacity(company, unit=unit)
    BillingCheckout.objects.create(user=owner, company=company, business_unit=unit,
                                   kind=BillingCheckout.Kind.EXTRA_NUMBER, status=BillingCheckout.Status.PAID,
                                   amount=Decimal("29.90"), payment_environment="sandbox")
    assert number_capacity(company) == 3
    assert_number_capacity(company, unit=unit)


def test_number_move_and_purchase_cannot_use_another_units_capacity(client, mp_settings):
    user = get_user_model().objects.create_user("scope-owner", password="test", email="scope-owner@example.test")
    company = Company.objects.create(name="Escopo", slug=f"scope-{uuid.uuid4().hex[:8]}", billing_status=Company.BillingStatus.ACTIVE)
    other_company = Company.objects.create(name="Outra", slug=f"other-{uuid.uuid4().hex[:8]}")
    Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
    first = company.business_units.get(is_default=True)
    extra = company.business_units.create(name="Eventos", slug="eventos")
    BillingCheckout.objects.create(user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
                                   status=BillingCheckout.Status.PAID, amount=Decimal("149.90"), payment_environment="sandbox")
    BillingCheckout.objects.create(user=user, company=company, business_unit=extra,
                                   kind=BillingCheckout.Kind.EXTRA_UNIT, status=BillingCheckout.Status.PAID,
                                   amount=Decimal("89.90"), payment_environment="sandbox")
    number = WhatsAppNumber.objects.create(company=company, business_unit=first,
        phone_number_id="scope-first", display_phone_number="+551100000002")
    WhatsAppNumber.objects.create(company=company, business_unit=extra,
        phone_number_id="scope-extra", display_phone_number="+551100000003")
    client.force_login(user)
    moved = client.patch(reverse("api-number-unit", args=[company.pk, number.pk]),
                         json.dumps({"business_unit_id": str(extra.pk)}), content_type="application/json")
    assert moved.status_code == 400
    number.refresh_from_db()
    assert number.business_unit_id == first.pk
    foreign = client.post(f"/api/v1/companies/{company.pk}/billing/extra-number/",
                          json.dumps({"business_unit_id": str(other_company.business_units.get(is_default=True).pk)}),
                          content_type="application/json", HTTP_IDEMPOTENCY_KEY="foreign-unit")
    assert foreign.status_code == 400
    assert not BillingCheckout.objects.filter(request_key="foreign-unit").exists()
