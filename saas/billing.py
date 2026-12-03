"""Gest Tech subscriptions. Commercial tenant sales remain separate."""

from datetime import timedelta
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import BillingCheckout, BusinessUnit, Company, WhatsAppNumber

PAYMENT_GRACE = timedelta(days=7)


class BillingProviderError(Exception):
    def __init__(self, message, *, definitive=False, status_code=None, error_codes=()):
        super().__init__(message)
        self.definitive = definitive
        self.status_code = status_code
        self.error_codes = tuple(error_codes)


def active_provider():
    if settings.SAAS_BILLING_PROVIDER == "asaas":
        return BillingCheckout.Provider.ASAAS
    if settings.SAAS_BILLING_PROVIDER == "mercado_pago":
        return BillingCheckout.Provider.MERCADO_PAGO
    raise BillingProviderError("Provedor de cobrança inválido.")


def active_environment():
    if active_provider() == BillingCheckout.Provider.ASAAS:
        from .asaas import mode
        return mode()
    from .mercado_pago import mode
    return mode()


def entitled_environment_q():
    if active_provider() == BillingCheckout.Provider.ASAAS:
        current = Q(provider=BillingCheckout.Provider.ASAAS, payment_environment=active_environment())
        if active_environment() == "production":
            current |= Q(provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="production")
        return current
    if settings.MERCADO_PAGO_MODE == "production":
        return Q(provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="production")
    if settings.DEBUG or settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST:
        return Q(provider=BillingCheckout.Provider.MERCADO_PAGO, payment_environment="sandbox")
    return Q(pk__isnull=True)


def checkout_link(checkout):
    return checkout.checkout_url


def provision_checkout(checkout):
    if checkout.provider == BillingCheckout.Provider.ASAAS:
        from .asaas import provision
        return provision(checkout)
    from .mercado_pago import provision
    return provision(checkout)


def unit_number_capacity(unit):
    """Slots are owned by a single unit; a lapsed subscription no longer counts."""
    company = unit.company
    legacy = company.billing_status == Company.BillingStatus.LEGACY
    included = max(1 if unit.is_default else 0, unit.legacy_number_allowance) if legacy else (1 if unit.is_default else 0)
    if not unit.is_default and not legacy:
        included += BillingCheckout.objects.filter(
            company=company, business_unit=unit, kind=BillingCheckout.Kind.EXTRA_UNIT,
            status=BillingCheckout.Status.PAID,
        ).filter(entitled_environment_q()).filter(
            Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE),
        ).count()
        included += BillingCheckout.objects.filter(
            company=company, business_unit=unit, kind=BillingCheckout.Kind.EXTRA_UNIT,
            cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now(),
        ).filter(entitled_environment_q()).exclude(status=BillingCheckout.Status.PAID).count()
    paid_slots = BillingCheckout.objects.filter(
        company=company, business_unit=unit, kind=BillingCheckout.Kind.EXTRA_NUMBER,
        status=BillingCheckout.Status.PAID,
    ).filter(entitled_environment_q()).filter(Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE)).count()
    paid_slots += BillingCheckout.objects.filter(
        company=company, business_unit=unit, kind=BillingCheckout.Kind.EXTRA_NUMBER,
        cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now(),
    ).filter(entitled_environment_q()).exclude(status=BillingCheckout.Status.PAID).count()
    if unit.is_default:
        # Existing checkouts created before the unit link are retained on the default unit.
        paid_slots += BillingCheckout.objects.filter(
            company=company, business_unit__isnull=True, kind=BillingCheckout.Kind.EXTRA_NUMBER,
            status=BillingCheckout.Status.PAID,
        ).filter(entitled_environment_q()).filter(
            Q(overdue_since__isnull=True) | Q(overdue_since__gte=timezone.now() - PAYMENT_GRACE),
        ).count()
        paid_slots += BillingCheckout.objects.filter(
            company=company, business_unit__isnull=True, kind=BillingCheckout.Kind.EXTRA_NUMBER,
            cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now(),
        ).filter(entitled_environment_q()).exclude(status=BillingCheckout.Status.PAID).count()
    return included + paid_slots


def number_capacity(company):
    return sum(unit_number_capacity(unit) for unit in BusinessUnit.objects.filter(company=company))


def trial_available(company, *, now=None):
    now = now or timezone.now()
    return company.trial_expires_at is not None and company.trial_expires_at > now


def number_billing_available(number):
    """Keep the oldest connected numbers entitled when a paid extra slot lapses."""
    # Admin changes must take effect even when a worker holds an older model instance.
    number = WhatsAppNumber.objects.select_related("company", "business_unit").filter(pk=number.pk).first()
    if number is None or not number.is_active:
        return False
    company = number.company
    if not company_billing_available(company):
        return False
    unit = number.business_unit or BusinessUnit.objects.get(company=company, is_default=True)
    if not unit.is_active:
        return False
    capacity = unit_number_capacity(unit)
    if capacity is None:
        return True
    eligible_ids = WhatsAppNumber.objects.filter(company=company, is_active=True).filter(
        Q(business_unit=unit) | (Q(business_unit__isnull=True) if unit.is_default else Q(pk__isnull=True)),
    ).order_by(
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
    if checkout.provider == BillingCheckout.Provider.ASAAS:
        from .asaas import cancel
        return cancel(checkout)
    from .mercado_pago import cancel
    return cancel(checkout)


def assert_number_capacity(company, *, unit=None, existing_number=None):
    if not company_billing_available(company):
        raise ValidationError({"detail": "A assinatura desta empresa não está ativa."})
    if unit is None:
        unit = BusinessUnit.objects.get(company=company, is_default=True)
    if unit.company_id != company.pk:
        raise ValidationError({"business_unit_id": "Unidade não encontrada nesta empresa."})
    capacity = unit_number_capacity(unit)
    registered = WhatsAppNumber.objects.filter(company=company).filter(
        Q(business_unit=unit) | (Q(business_unit__isnull=True) if unit.is_default else Q(pk__isnull=True)),
    ).count()
    if (existing_number is not None and existing_number.company_id == company.pk
            and (existing_number.business_unit_id == unit.pk or existing_number.business_unit_id is None and unit.is_default)
            and (existing_number.is_active or registered <= capacity)):
        return
    if not unit.is_default:
        raise ValidationError({"detail": "Para outro segmento, contrate uma nova empresa."})
    if registered >= capacity:
        raise ValidationError({"detail": "Contrate um número adicional para esta empresa antes de conectá-lo."})
