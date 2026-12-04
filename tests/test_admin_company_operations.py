from datetime import timedelta
from decimal import Decimal

import pytest
from django.apps import apps
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.test import RequestFactory
from django.utils import timezone

from saas.billing import accessible_companies, active_environment, company_billing_available, number_billing_available
from saas.admin import BillingAuditAdmin, BusinessUnitReviewAdmin, PlanVersionAdmin
from saas.models import BillingCheckout, CatalogCategory, CatalogItem, Company, KnowledgeChunk, Membership, PlanPriceRevision, Sale


pytestmark = pytest.mark.django_db


def test_superuser_can_view_change_delete_every_saas_model_in_admin(tenant_data):
    superuser = get_user_model().objects.create_superuser("all-models", password="test")
    request = RequestFactory().get("/admin/")
    request.user = superuser
    listed = {
        item["model"]
        for app in admin.site.get_app_list(request)
        for item in app["models"]
    }
    assert set(apps.get_app_config("saas").get_models()) <= listed
    for model, model_admin in admin.site._registry.items():
        if model._meta.app_label == "saas":
            assert model_admin.has_view_permission(request), model.__name__
            assert model_admin.has_change_permission(request), model.__name__
            assert model_admin.has_delete_permission(request), model.__name__
            assert model_admin.get_form(request).base_fields, model.__name__
    chunk_form = admin.site._registry[KnowledgeChunk].get_form(request)
    assert {"content", "embedding"} <= set(chunk_form.base_fields)
    company_form = admin.site._registry[Company].get_form(request, tenant_data["company"])
    assert {"trial_expires_at", "archived_at", "billing_status"} <= set(company_form.base_fields)

    staff = get_user_model().objects.create_user("staff-all-permissions", password="test", is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(content_type__app_label="saas"))
    request.user = staff
    assert not admin.site._registry[Company].has_delete_permission(request)
    for model, model_admin in admin.site._registry.items():
        if isinstance(model_admin, (BillingAuditAdmin, BusinessUnitReviewAdmin, PlanVersionAdmin)):
            assert not model_admin.has_view_permission(request), model.__name__
            assert not model_admin.has_change_permission(request), model.__name__
            assert not model_admin.has_delete_permission(request), model.__name__


def admin_action(client, superuser, action, company):
    client.force_login(superuser)
    return client.post(
        reverse("admin:saas_company_changelist"),
        {"action": action, "_selected_action": [str(company.pk)]},
    )


@pytest.mark.parametrize("days", [7, 14, 30])
def test_user_admin_grants_trial_to_single_owned_company(client, tenant_data, days):
    user = tenant_data["user"]
    company = tenant_data["company"]
    company.billing_status = Company.BillingStatus.PENDING
    company.save(update_fields=["billing_status"])
    Membership.objects.filter(user=user, company=company).update(role=Membership.Role.OWNER)
    checkout = BillingCheckout.objects.create(
        company=company, user=user, kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PENDING, amount=Decimal("149.90"),
    )
    superuser = get_user_model().objects.create_superuser(f"trial-admin-{days}", password="test")
    client.force_login(superuser)
    before = timezone.now()
    response = client.post(
        reverse("admin:auth_user_changelist"),
        {"action": f"grant_trial_{days}", "_selected_action": [str(user.pk)]},
    )
    assert response.status_code == 302
    company.refresh_from_db()
    assert before + timedelta(days=days) <= company.trial_expires_at <= timezone.now() + timedelta(days=days)
    assert company_billing_available(company)
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.PENDING
    assert LogEntry.objects.filter(object_id=str(company.pk), user=superuser).exists()
    company.trial_expires_at = timezone.now() - timedelta(seconds=1)
    company.save(update_fields=["trial_expires_at"])
    assert not company_billing_available(company)


def test_user_admin_skips_ambiguous_and_non_owner_users(client, tenant_data):
    owner = tenant_data["user"]
    company = tenant_data["company"]
    other_company = tenant_data["company_b"]
    Membership.objects.filter(user=owner, company=company).update(role=Membership.Role.OWNER)
    Membership.objects.create(user=owner, company=other_company, role=Membership.Role.OWNER)
    non_owner = tenant_data["other"]
    superuser = get_user_model().objects.create_superuser("trial-admin-ambiguous", password="test")
    client.force_login(superuser)
    response = client.post(
        reverse("admin:auth_user_changelist"),
        {"action": "grant_trial_7", "_selected_action": [str(owner.pk), str(non_owner.pk)]},
        follow=True,
    )
    assert response.status_code == 200
    assert any("2 usuário(s) ignorado(s)" in str(message) for message in list(response.context["messages"]))
    company.refresh_from_db()
    other_company.refresh_from_db()
    assert company.trial_expires_at is None
    assert other_company.trial_expires_at is None


def test_user_admin_does_not_grant_trial_to_archived_company(client, tenant_data):
    user = tenant_data["user"]
    company = tenant_data["company"]
    Membership.objects.filter(user=user, company=company).update(role=Membership.Role.OWNER)
    company.archived_at = timezone.now()
    company.save(update_fields=["archived_at"])
    superuser = get_user_model().objects.create_superuser("trial-admin-archived", password="test")
    client.force_login(superuser)
    response = client.post(
        reverse("admin:auth_user_changelist"),
        {"action": "grant_trial_7", "_selected_action": [str(user.pk)]},
    )
    assert response.status_code == 302
    company.refresh_from_db()
    assert company.trial_expires_at is None


def test_staff_cannot_grant_trial_through_user_admin(client, tenant_data):
    owner = tenant_data["user"]
    company = tenant_data["company"]
    Membership.objects.filter(user=owner, company=company).update(role=Membership.Role.OWNER)
    staff = get_user_model().objects.create_user("trial-staff", password="test", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="view_user"))
    staff.user_permissions.add(Permission.objects.get(codename="change_user"))
    client.force_login(staff)
    response = client.post(
        reverse("admin:auth_user_changelist"),
        {"action": "grant_trial_7", "_selected_action": [str(owner.pk)]},
    )
    assert response.status_code in (200, 302)
    company.refresh_from_db()
    assert company.trial_expires_at is None


@pytest.mark.parametrize("days", [7, 14, 30])
def test_trial_grant_expires_without_changing_checkout(client, tenant_data, days):
    company = tenant_data["company"]
    company.billing_status = Company.BillingStatus.PENDING
    company.save(update_fields=["billing_status"])
    checkout = BillingCheckout.objects.create(
        company=company, user=tenant_data["user"],
        kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PENDING, amount=Decimal("249.90"),
    )
    superuser = get_user_model().objects.create_superuser("super", password="test")
    assert not company_billing_available(company)
    before = timezone.now()
    response = admin_action(client, superuser, f"grant_trial_{days}", company)
    assert response.status_code == 302
    company.refresh_from_db()
    assert before + timedelta(days=days) <= company.trial_expires_at <= timezone.now() + timedelta(days=days)
    assert company_billing_available(company)
    assert company in accessible_companies()
    assert number_billing_available(tenant_data["number"])
    client.force_login(tenant_data["user"])
    assert len(client.get(reverse("api-companies")).json()) == 1
    assert client.get(reverse("api-company", args=[company.pk])).status_code == 200
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.PENDING
    assert LogEntry.objects.filter(object_id=str(company.pk), user=superuser).exists()

    company.trial_expires_at = timezone.now() - timedelta(seconds=1)
    company.save(update_fields=["trial_expires_at"])
    assert not company_billing_available(company)
    assert company not in accessible_companies()
    assert not number_billing_available(tenant_data["number"])
    client.force_login(tenant_data["user"])
    assert client.get(reverse("api-companies")).json() == []
    assert client.get(reverse("api-company", args=[company.pk])).status_code == 404


def test_archive_preserves_sales_and_checkout_and_restore_rechecks_access(client, tenant_data, settings):
    settings.ASAAS_BASE_URL = "https://api-sandbox.asaas.com/v3"
    settings.DEBUG = True
    company = tenant_data["company"]
    checkout = BillingCheckout.objects.create(
        company=company, user=tenant_data["user"],
        kind=BillingCheckout.Kind.FIRST_COMPANY,
        status=BillingCheckout.Status.PAID, amount=Decimal("249.90"),
        payment_environment=active_environment(),
    )
    sale = Sale.objects.create(
        company=company, contact=tenant_data["contact"], sold_at=timezone.now(),
        subtotal=Decimal("10.00"), total=Decimal("10.00"),
        idempotency_key="admin-archive-test", payload_hash="test",
    )
    superuser = get_user_model().objects.create_superuser("super", password="test")
    assert admin_action(client, superuser, "archive_companies", company).status_code == 302
    company.refresh_from_db()
    assert company.archived_at is not None
    assert not company_billing_available(company)
    assert company not in accessible_companies()
    assert not number_billing_available(tenant_data["number"])
    assert Sale.objects.filter(pk=sale.pk).exists()
    assert BillingCheckout.objects.filter(pk=checkout.pk, status=BillingCheckout.Status.PAID).exists()
    company.billing_status = Company.BillingStatus.ACTIVE
    company.save(update_fields=["billing_status"])
    assert not company_billing_available(company)
    assert admin_action(client, superuser, "restore_companies", company).status_code == 302
    company.refresh_from_db()
    assert company.archived_at is None
    assert company_billing_available(company)


def test_trial_grant_converts_legacy_company_to_time_limited_access(client, tenant_data):
    company = tenant_data["company"]
    superuser = get_user_model().objects.create_superuser("super", password="test")
    assert admin_action(client, superuser, "grant_trial_7", company).status_code == 302
    company.refresh_from_db()
    assert company.billing_status == Company.BillingStatus.PENDING
    assert company_billing_available(company)
    company.trial_expires_at = timezone.now() - timedelta(seconds=1)
    company.save(update_fields=["trial_expires_at"])
    assert not company_billing_available(company)
    assert company not in accessible_companies()


def test_staff_cannot_grant_trial_or_archive_with_forged_admin_post(client, tenant_data):
    company = tenant_data["company"]
    staff = tenant_data["user"]
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    staff.user_permissions.add(Permission.objects.get(codename="change_company"))
    staff.user_permissions.add(Permission.objects.get(codename="view_company"))
    staff.user_permissions.add(Permission.objects.get(codename="change_membership"))
    staff.user_permissions.add(Permission.objects.get(codename="change_whatsappnumber"))
    client.force_login(staff)
    url = reverse("admin:saas_company_changelist")
    assert client.get(url).status_code == 200
    for action in ("grant_trial_7", "grant_trial_14", "archive_companies"):
        client.post(url, {"action": action, "_selected_action": [str(company.pk)]})
    company.refresh_from_db()
    assert company.trial_expires_at is None
    assert company.archived_at is None
    assert client.get(reverse("admin:saas_company_add")).status_code == 403
    assert client.get(reverse("admin:saas_billingcheckout_changelist")).status_code == 403
    membership = tenant_data["company"].memberships.get(user=staff)
    assert client.post(reverse("admin:saas_membership_change", args=[membership.pk]), {"role": "owner"}).status_code == 403
    assert client.post(reverse("admin:saas_whatsappnumber_change", args=[tenant_data["number"].pk]), {"is_active": "on"}).status_code == 403
    membership.refresh_from_db()
    assert membership.role == "admin"


def test_only_superuser_can_edit_and_request_deletion_of_billing_history(client, tenant_data):
    checkout = BillingCheckout.objects.create(
        company=tenant_data["company"], user=tenant_data["user"],
        kind=BillingCheckout.Kind.FIRST_COMPANY, amount=Decimal("249.90"),
    )
    superuser = get_user_model().objects.create_superuser("super", password="test")
    client.force_login(superuser)
    assert client.get(reverse("admin:saas_billingcheckout_changelist")).status_code == 200
    change_url = reverse("admin:saas_billingcheckout_change", args=[checkout.pk])
    delete_url = reverse("admin:saas_billingcheckout_delete", args=[checkout.pk])
    assert client.get(change_url).status_code == 200
    assert client.post(change_url, {
        "user": str(checkout.user_id), "company": str(checkout.company_id),
        "kind": checkout.kind, "status": BillingCheckout.Status.REVIEW,
        "amount": "249.90", "provider": checkout.provider,
        "payment_method": checkout.payment_method,
        "payment_environment": checkout.payment_environment,
        "_save": "Salvar",
    }).status_code == 302
    checkout.refresh_from_db()
    assert checkout.status == BillingCheckout.Status.REVIEW
    assert client.get(delete_url).status_code == 200

    staff = tenant_data["user"]
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    staff.user_permissions.add(*Permission.objects.filter(codename__in=(
        "view_billingcheckout", "change_billingcheckout", "delete_billingcheckout",
    )))
    client.force_login(staff)
    assert client.get(change_url).status_code == 403
    assert client.get(delete_url).status_code == 403
    assert client.post(delete_url, {"post": "yes"}).status_code == 403
    assert BillingCheckout.objects.filter(pk=checkout.pk).exists()

    client.force_login(superuser)
    assert client.post(delete_url, {"post": "yes"}).status_code == 302
    assert not BillingCheckout.objects.filter(pk=checkout.pk).exists()


def test_company_admin_cascades_related_data_for_authorized_staff_only(client, tenant_data):
    company = tenant_data["company"]
    other = tenant_data["company_b"]
    staff = tenant_data["user"]
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    staff.user_permissions.add(*Permission.objects.filter(codename__in=("view_company", "delete_company")))
    sale = Sale.objects.create(
        company=company, contact=tenant_data["contact"], conversation=tenant_data["conversation"],
        sold_at=timezone.now(), subtotal=Decimal("10.00"), total=Decimal("10.00"),
        idempotency_key="cascade-test", payload_hash="test",
    )
    from saas.models import BillingEvent, SaleLine
    SaleLine.objects.create(sale=sale, name="Serviço", kind="service", quantity=1,
                            unit="unidade", unit_price=10, line_total=10)
    checkout = BillingCheckout.objects.create(
        company=company, user=staff, kind=BillingCheckout.Kind.FIRST_COMPANY,
        amount=Decimal("149.90"), status=BillingCheckout.Status.PENDING,
    )
    event = BillingEvent.objects.create(event_id="cascade-event", event_type="subscription_preapproval", checkout=checkout)
    client.force_login(staff)
    own_url = reverse("admin:saas_company_delete", args=[company.pk])
    other_url = reverse("admin:saas_company_delete", args=[other.pk])
    assert client.get(own_url).status_code == 200
    assert client.post(other_url, {"post": "yes"}).status_code in (302, 403, 404)
    assert Company.objects.filter(pk=other.pk).exists()
    assert client.post(own_url, {"post": "yes"}).status_code == 302
    assert not Company.objects.filter(pk=company.pk).exists()
    assert not Sale.objects.filter(pk=sale.pk).exists()
    assert not BillingCheckout.objects.filter(pk=checkout.pk).exists()
    assert not BillingEvent.objects.filter(pk=event.pk).exists()
    assert Company.objects.filter(pk=other.pk).exists()


def test_company_admin_blocks_deletion_with_live_subscription(client, tenant_data):
    company = tenant_data["company"]
    staff = tenant_data["user"]
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    staff.user_permissions.add(*Permission.objects.filter(codename__in=("view_company", "delete_company")))
    BillingCheckout.objects.create(
        company=company, user=staff, kind=BillingCheckout.Kind.FIRST_COMPANY,
        amount=Decimal("149.90"), status=BillingCheckout.Status.PAID,
        asaas_subscription_id="sub_live_subscription_test",
    )
    client.force_login(staff)
    url = reverse("admin:saas_company_delete", args=[company.pk])
    assert client.post(url, {"post": "yes"}).status_code == 403
    assert Company.objects.filter(pk=company.pk).exists()


def test_manual_catalog_item_rejects_cross_company_relations(tenant_data):
    from saas.admin import CatalogItemAdmin

    category = CatalogCategory.objects.create(company=tenant_data["company_b"], name="Outra")
    item = CatalogItem(company=tenant_data["company"], name="Produto", kind="product")
    form = CatalogItemAdmin.Form(data={
        "company": str(tenant_data["company"].pk),
        "category": category.pk,
        "name": "Produto", "kind": "product", "price_mode": "quote", "unit": "unidade",
    }, instance=item)
    assert not form.is_valid()
    assert "Categoria pertence a outra empresa" in str(form.errors)


def test_plan_price_requires_reason_and_superuser(client, tenant_data):
    plan = tenant_data["company"].plan
    payload = {
        "name": plan.name,
        "included_business_units": 2,
        "included_whatsapp_numbers": 2,
        "first_company_monthly_price": "249.90",
        "extra_company_monthly_price": "199.90",
        "additional_whatsapp_monthly_price": "35.00",
        "reason": "",
    }
    staff = tenant_data["user"]
    staff.is_staff = True
    staff.save(update_fields=["is_staff"])
    staff.user_permissions.add(Permission.objects.get(codename="change_planversion"))
    client.force_login(staff)
    url = reverse("admin:saas_planversion_change", args=[plan.pk])
    assert client.post(url, payload).status_code == 403

    superuser = get_user_model().objects.create_superuser("price-super", password="test")
    client.force_login(superuser)
    response = client.post(url, payload)
    assert response.status_code == 200
    assert "Informe um motivo" in response.content.decode()
    plan.refresh_from_db()
    assert plan.additional_whatsapp_monthly_price == Decimal("29.90")
    assert not PlanPriceRevision.objects.exists()


def test_plan_deletion_previews_protected_companies(client, tenant_data):
    plan = tenant_data["company"].plan
    superuser = get_user_model().objects.create_superuser("protected-preview", password="test")
    client.force_login(superuser)
    request = RequestFactory().get("/admin/")
    request.user = superuser
    plan_admin = admin.site._registry[type(plan)]
    assert plan_admin.has_delete_permission(request, plan)
    _, _, _, protected = plan_admin.get_deleted_objects([plan], request)
    assert protected
    url = reverse("admin:saas_planversion_delete", args=[plan.pk])
    preview = client.get(url)
    assert preview.status_code == 200
    assert tenant_data["company"].name in preview.content.decode()
    assert client.post(url, {"post": "yes"}).status_code == 200
    assert type(plan).objects.filter(pk=plan.pk).exists()
