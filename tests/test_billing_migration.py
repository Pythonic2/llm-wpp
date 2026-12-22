"""Exercise cleanup of abandoned checkout attempts on historical schema."""

from decimal import Decimal

import pytest
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from saas.models import BillingCheckout, BillingCustomer, BillingEvent, Company, WhatsAppNumber


@pytest.mark.django_db(transaction=True)
def test_old_checkout_cleanup_fails_closed_then_removes_attempts_and_ids():
    before = ("saas", "0027_mercado_pago_checkout")
    latest = ("saas", "0037_billing_pix_method")
    executor = MigrationExecutor(connection)
    executor.migrate([before])
    historical = executor.loader.project_state([before]).apps
    User = historical.get_model(*settings.AUTH_USER_MODEL.split("."))
    Plan = historical.get_model("saas", "PlanVersion")
    for version, first_price, extra_price, number_price, included in (
        (2, "249.90", "199.90", "49.90", 2),
        (3, "149.90", "89.90", "29.90", 1),
    ):
        Plan.objects.get_or_create(code="basic", version=version, defaults={
            "name": "Básico", "included_business_units": included,
            "included_whatsapp_numbers": included,
            "first_company_monthly_price": Decimal(first_price),
            "extra_company_monthly_price": Decimal(extra_price),
            "additional_whatsapp_monthly_price": Decimal(number_price),
        })
    OldCompany = historical.get_model("saas", "Company")
    Customer = historical.get_model("saas", "BillingCustomer")
    Checkout = historical.get_model("saas", "BillingCheckout")
    Event = historical.get_model("saas", "BillingEvent")
    user = User.objects.create(username="legacy-migration-buyer", email="buyer@example.test")
    company = OldCompany.objects.create(name="Antes", slug="before-migration", plan=Plan.objects.get(code="basic", version=2))
    Customer.objects.create(user=user, full_name="Buyer", asaas_customer_id="legacy-customer-test")
    pending = Checkout.objects.create(
        user=user, company=company, kind="first_company", status="pending",
        amount=Decimal("249.90"), provider="asaas", asaas_checkout_id="legacy-attempt-test",
    )
    Event.objects.create(event_id="legacy-event-test", event_type="CHECKOUT_PAID", checkout=pending)
    paid = Checkout.objects.create(
        user=user, company=company, kind="extra_number", status="paid",
        amount=Decimal("29.90"), provider="asaas", asaas_subscription_id="legacy-sub-test",
    )
    try:
        with pytest.raises(RuntimeError, match="cobrança antiga paga"):
            MigrationExecutor(connection).migrate([latest])
        Checkout.objects.filter(pk=paid.pk).delete()
        MigrationExecutor(connection).migrate([latest])
        assert not BillingCheckout.objects.filter(pk=pending.pk).exists()
        assert not BillingEvent.objects.filter(event_id="legacy-event-test").exists()
        assert BillingCustomer.objects.filter(user_id=user.pk).exists()
        migrated_company = MigrationExecutor(connection).loader.project_state([latest]).apps.get_model("saas", "Company")
        assert migrated_company.objects.get(pk=company.pk).plan.version == 3
    finally:
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_new_migration_links_existing_numbers_to_default_unit():
    before = ("saas", "0030_remove_old_billing_profile")
    latest = ("saas", "0037_billing_pix_method")
    executor = MigrationExecutor(connection)
    executor.migrate([before])
    historical = executor.loader.project_state([before]).apps
    OldCompany = historical.get_model("saas", "Company")
    OldNumber = historical.get_model("saas", "WhatsAppNumber")
    OldUnit = historical.get_model("saas", "BusinessUnit")
    company = OldCompany.objects.create(name="Vínculo", slug="vinculo-migration")
    unit = OldUnit.objects.create(company=company, name="Geral", slug="geral", is_default=True)
    number = OldNumber.objects.create(company=company, business_unit=None,
                                    phone_number_id="migration-null-unit", display_phone_number="+551100000004")
    try:
        MigrationExecutor(connection).migrate([latest])
        assert WhatsAppNumber.objects.get(pk=number.pk).business_unit_id == unit.pk
    finally:
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_asaas_only_migration_removes_unpaid_legacy_and_fails_for_paid():
    before = ("saas", "0034_billingcheckout_asaas_checkout_id_and_more")
    latest = ("saas", "0037_billing_pix_method")
    MigrationExecutor(connection).migrate([before])
    historical = MigrationExecutor(connection).loader.project_state([before]).apps
    User = historical.get_model(*settings.AUTH_USER_MODEL.split("."))
    OldCompany = historical.get_model("saas", "Company")
    Checkout = historical.get_model("saas", "BillingCheckout")
    user = User.objects.create(username="migration-legacy-user")
    company = OldCompany.objects.create(name="Legado", slug="legacy-mp-migration")
    pending = Checkout.objects.create(
        user=user, company=company, kind="first_company", status="pending",
        amount=Decimal("149.90"), provider="mercado_pago", payment_environment="production",
    )
    paid = Checkout.objects.create(
        user=user, company=company, kind="extra_number", status="paid",
        amount=Decimal("29.90"), provider="mercado_pago", payment_environment="production",
        last_payment_id="payment-present",
    )
    try:
        with pytest.raises(RuntimeError, match="estado inesperado"):
            MigrationExecutor(connection).migrate([latest])
        assert Checkout.objects.filter(pk=pending.pk).exists()
        Checkout.objects.filter(pk=paid.pk).delete()
        MigrationExecutor(connection).migrate([latest])
        assert not BillingCheckout.objects.filter(pk=pending.pk).exists()
        assert BillingCheckout._meta.get_field("provider").default == "asaas"
        assert BillingCheckout._meta.get_field("payment_method").default == "credit_card"
    finally:
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
