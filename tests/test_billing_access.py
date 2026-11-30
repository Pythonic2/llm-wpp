"""Entitlements and tenant boundaries for Mercado Pago subscriptions."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from saas.billing import accessible_companies, company_billing_available, number_billing_available, number_capacity
from saas.models import BillingCheckout, Company, WhatsAppNumber


pytestmark = pytest.mark.django_db


def paid_checkout(company, user, *, kind=BillingCheckout.Kind.FIRST_COMPANY, environment="sandbox"):
    return BillingCheckout.objects.create(
        company=company, user=user, kind=kind, amount=Decimal("149.90"),
        status=BillingCheckout.Status.PAID, payment_environment=environment,
    )


def test_number_access_uses_current_database_state(tenant_data):
    number = tenant_data["number"]
    assert number_billing_available(number)
    WhatsAppNumber.objects.filter(pk=number.pk).update(is_active=False)
    assert not number_billing_available(number)


def test_paid_access_requires_matching_environment_and_is_company_scoped(tenant_data, settings):
    settings.MERCADO_PAGO_MODE = "test"
    settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = True
    company, other = tenant_data["company"], tenant_data["company_b"]
    company.billing_status = Company.BillingStatus.ACTIVE
    other.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    other.save(update_fields=["billing_status"])
    checkout = paid_checkout(company, tenant_data["user"], environment="production")
    assert not company_billing_available(company)
    checkout.payment_environment = "sandbox"
    checkout.save(update_fields=["payment_environment"])
    assert company_billing_available(company)
    assert not company_billing_available(other)
    assert company in accessible_companies()
    assert other not in accessible_companies()


def test_paid_number_slots_belong_only_to_their_company(tenant_data, settings):
    settings.MERCADO_PAGO_MODE = "test"
    settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = True
    company, other = tenant_data["company"], tenant_data["company_b"]
    company.billing_status = other.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    other.save(update_fields=["billing_status"])
    paid_checkout(company, tenant_data["user"])
    paid_checkout(other, tenant_data["other"])
    assert number_capacity(company) == 1
    assert number_capacity(other) == 1
    paid_checkout(company, tenant_data["user"], kind=BillingCheckout.Kind.EXTRA_NUMBER)
    assert number_capacity(company) == 2
    assert number_capacity(other) == 1
    second = WhatsAppNumber.objects.create(
        company=company, phone_number_id="second-company-slot", display_phone_number="+5511999999999",
    )
    assert number_billing_available(second)
    third = WhatsAppNumber.objects.create(
        company=company, phone_number_id="third-company-slot", display_phone_number="+5511888888888",
    )
    assert not number_billing_available(third)


def test_overdue_grace_period_and_cancelled_access_expire(tenant_data, settings):
    settings.MERCADO_PAGO_MODE = "test"
    settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = True
    company = tenant_data["company"]
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    checkout = paid_checkout(company, tenant_data["user"])
    checkout.overdue_since = timezone.now() - timedelta(days=6)
    checkout.save(update_fields=["overdue_since"])
    assert company_billing_available(company)
    checkout.overdue_since = timezone.now() - timedelta(days=8)
    checkout.save(update_fields=["overdue_since"])
    assert not company_billing_available(company)
    checkout.status = BillingCheckout.Status.REVOKED
    checkout.cancel_confirmed_at = timezone.now()
    checkout.cancel_access_until = timezone.now() + timedelta(hours=1)
    checkout.save(update_fields=["status", "cancel_confirmed_at", "cancel_access_until"])
    assert company_billing_available(company)
    checkout.cancel_access_until = timezone.now() - timedelta(seconds=1)
    checkout.save(update_fields=["cancel_access_until"])
    assert not company_billing_available(company)


def test_test_payment_never_entitles_public_production(tenant_data, settings):
    settings.MERCADO_PAGO_MODE = "test"
    settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST = False
    settings.DEBUG = False
    company = tenant_data["company"]
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    paid_checkout(company, tenant_data["user"])
    assert not company_billing_available(company)
    assert company not in accessible_companies()
