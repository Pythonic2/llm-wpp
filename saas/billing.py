"""Gest Tech subscriptions. Commercial tenant sales remain separate."""

from datetime import timedelta
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import BillingCheckout, Company, WhatsAppNumber

PAYMENT_GRACE = timedelta(days=7)


class BillingProviderError(Exception):
    def __init__(self, message, *, definitive=False, status_code=None, error_codes=()):
        super().__init__(message)
        self.definitive = definitive
        self.status_code = status_code
        self.error_codes = tuple(error_codes)


def active_environment():
    from .mercado_pago import mode
    return mode()


def entitled_environment_q():
    if settings.MERCADO_PAGO_MODE == "production":
        return Q(provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="production")
    if settings.DEBUG or settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST:
        return Q(provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="sandbox")
    return Q(pk__isnull=True)


def checkout_link(checkout):
    return checkout.checkout_url


def provision_checkout(checkout):
    from .mercado_pago import provision
    return provision(checkout)


def number_capacity(company):
    if company.billing_status == Company.BillingStatus.LEGACY:
        return None  # Preserve existing tenants until they opt into self-service billing.
    from .business_units import plan_for

    included = plan_for(company).included_whatsapp_numbers
    paid_slots = BillingCheckout.objects.filter(
        company=company, kind=BillingCheckout.Kind.EXTRA_NUMBER, status=BillingCheckout.Status.PAID,
    ).filter(entitled_environment_q()).filter(Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE)).count()
    paid_slots += BillingCheckout.objects.filter(
        company=company, kind=BillingCheckout.Kind.EXTRA_NUMBER,
        cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now(),
    ).filter(entitled_environment_q()).exclude(status=BillingCheckout.Status.PAID).count()
    return included + paid_slots


def trial_available(company, *, now=None):
    now = now or timezone.now()
    return company.trial_expires_at is not None and company.trial_expires_at > now


def number_billing_available(number):
    """Keep the oldest connected numbers entitled when a paid extra slot lapses."""
    company = number.company
    if not number.is_active or not company_billing_available(company):
        return False
    capacity = number_capacity(company)
    if capacity is None:
        return True
    eligible_ids = WhatsAppNumber.objects.filter(company=company, is_active=True).order_by(
        "created_at", "pk",
    ).values_list("pk", flat=True)[:capacity]
    return number.pk in eligible_ids


def company_billing_available(company):
    if company.archived_at is not None:
        return False
    if company.billing_status == Company.BillingStatus.LEGACY:
        return True
    if trial_available(company):
        return True
    if BillingCheckout.objects.filter(
        company=company, kind__in=[BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY],
        cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now(),
    ).filter(entitled_environment_q()).exists():
        return True
    if company.billing_status != Company.BillingStatus.ACTIVE:
        return False
    return BillingCheckout.objects.filter(
        company=company,
        kind__in=[BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY],
        status=BillingCheckout.Status.PAID,
    ).filter(entitled_environment_q()).filter(Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE)).exists()


def accessible_companies():
    now = timezone.now()
    entitled_ids = BillingCheckout.objects.filter(
        kind__in=[BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY],
        status=BillingCheckout.Status.PAID,
    ).filter(entitled_environment_q()).filter(Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE)).values("company_id")
    cancelled_entitled_ids = BillingCheckout.objects.filter(
        kind__in=[BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY],
        cancel_confirmed_at__isnull=False, cancel_access_until__gt=now,
    ).filter(entitled_environment_q()).values("company_id")
    return Company.objects.filter(archived_at__isnull=True).filter(Q(billing_status=Company.BillingStatus.LEGACY) | Q(
        trial_expires_at__gt=now,
    ) | Q(
        billing_status=Company.BillingStatus.ACTIVE, pk__in=entitled_ids,
    ) | Q(
        pk__in=cancelled_entitled_ids,
    ))


def cancel_subscription_at_period_end(checkout):
    from .mercado_pago import cancel
    return cancel(checkout)


def assert_number_capacity(company, *, existing_number=None):
    if not company_billing_available(company):
        raise ValidationError({"detail": "A assinatura desta empresa não está ativa."})
    if existing_number is not None and existing_number.is_active:
        return
    capacity = number_capacity(company)
    if capacity is None:
        return
    used = WhatsAppNumber.objects.filter(company=company, is_active=True).count()
    if used >= capacity:
        raise ValidationError({"detail": "O limite de números desta empresa foi atingido. Contrate uma vaga adicional."})
