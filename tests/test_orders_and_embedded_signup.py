from unittest.mock import Mock, patch

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
import httpx

from saas.meta import access_token_for_number, encrypt_access_token
from saas.models import BusinessUnit, CatalogItem, Membership, Message, Order, OrderStatusEvent, MerchantCheckout, MerchantPaymentConnection
from saas.order_review import prepare_lines


def reviewed_order(tenant_data):
    company = tenant_data["company"]
    unit = company.business_units.get(is_default=True)
    item = CatalogItem.objects.create(company=company, business_unit=unit, name="Serviço", kind="service", sale_price="100.00")
    order = Order.objects.create(company=company, business_unit=unit, conversation=tenant_data["conversation"])
    order.items, order.subtotal = prepare_lines(order, [{"catalog_item_id": str(item.pk), "quantity": "1", "unit_price": "100.00", "reviewed": True}])
    order.total = order.subtotal
    order.payment_provider = "asaas"
    order.payment_method = "pix"
    order.save(update_fields=["items", "subtotal", "total", "payment_provider", "payment_method"])
    return order


def ready_checkout(order):
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="asaas", state="connected")
    return MerchantCheckout.objects.create(order=order, connection=connection, state="ready", provider_reference="link-test",
                                           provider_url="https://sandbox.asaas.com/c/test", amount=order.total)


def test_number_token_is_encrypted_and_can_be_opened(settings):
    settings.WHATSAPP_TOKEN_ENCRYPTION_KEY = Fernet.generate_key().decode()
    encrypted = encrypt_access_token("customer-secret")
    assert "customer-secret" not in encrypted
    assert access_token_for_number(Mock(access_token_encrypted=encrypted)) == "customer-secret"


@pytest.mark.django_db
def test_order_list_is_tenant_isolated(client, tenant_data):
    order = Order.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        items=[{"name": "100 doces", "quantity": "100"}],
    )
    other_order = Order.objects.create(
        company=tenant_data["company_b"],
        conversation=tenant_data["conversation"].__class__.objects.create(
            company=tenant_data["company_b"], whatsapp_number=tenant_data["number_b"],
            contact=tenant_data["contact_b"],
        ),
    )
    client.force_login(tenant_data["user"])
    response = client.get(reverse("api-orders", args=[tenant_data["company"].pk]))
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["results"]] == [str(order.pk)]
    assert str(other_order.pk) not in str(response.json())


@pytest.mark.django_db
def test_pending_order_requires_human_catalog_selection_before_approval(client, tenant_data):
    unit = tenant_data["company"].business_units.get(is_default=True)
    item = CatalogItem.objects.create(
        company=tenant_data["company"], business_unit=unit,
        name="Higienização de estofados", kind=CatalogItem.Kind.SERVICE,
    )
    order = Order.objects.create(
        company=tenant_data["company"], business_unit=unit,
        conversation=tenant_data["conversation"], items=[],
    )
    client.force_login(tenant_data["user"])
    approve = reverse("api-order-decision", args=[tenant_data["company"].pk, order.pk, "approve"])
    assert client.post(approve).status_code == 400
    detail = reverse("api-order-detail", args=[tenant_data["company"].pk, order.pk])
    response = client.patch(detail, {"catalog_item_id": str(item.pk)}, content_type="application/json")
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.items[0]["catalog_item_id"] == str(item.pk)
    assert order.items[0]["reviewed"] is False
    assert order.total is None
    assert order.status == Order.Status.PENDING


@pytest.mark.django_db
def test_order_item_assignment_rejects_other_company_unit_inactive_and_decided(client, tenant_data):
    unit = tenant_data["company"].business_units.get(is_default=True)
    other_unit = BusinessUnit.objects.create(company=tenant_data["company"], name="Outra", slug="outra")
    item = CatalogItem.objects.create(company=tenant_data["company"], business_unit=unit, name="Higienização", kind=CatalogItem.Kind.SERVICE)
    wrong_unit = CatalogItem.objects.create(company=tenant_data["company"], business_unit=other_unit, name="Outro serviço", kind=CatalogItem.Kind.SERVICE)
    foreign = CatalogItem.objects.create(company=tenant_data["company_b"], business_unit=tenant_data["company_b"].business_units.get(is_default=True), name="Estrangeiro", kind=CatalogItem.Kind.SERVICE)
    inactive = CatalogItem.objects.create(company=tenant_data["company"], business_unit=unit, name="Inativo", kind=CatalogItem.Kind.SERVICE, is_active=False)
    order = Order.objects.create(company=tenant_data["company"], business_unit=unit, conversation=tenant_data["conversation"], items=[])
    detail = reverse("api-order-detail", args=[tenant_data["company"].pk, order.pk])
    client.force_login(tenant_data["user"])
    for candidate in (wrong_unit, foreign, inactive):
        assert client.patch(detail, {"catalog_item_id": str(candidate.pk)}, content_type="application/json").status_code == 400
    assert client.patch(detail, {"catalog_item_id": str(item.pk)}, content_type="application/json").status_code == 200
    order.status = Order.Status.REJECTED
    order.save(update_fields=["status"])
    assert client.patch(detail, {"catalog_item_id": str(item.pk)}, content_type="application/json").status_code == 400


@pytest.mark.django_db
def test_order_item_assignment_requires_admin_and_single_pending_item(client, tenant_data):
    unit = tenant_data["company"].business_units.get(is_default=True)
    item = CatalogItem.objects.create(company=tenant_data["company"], business_unit=unit, name="Higienização", kind=CatalogItem.Kind.SERVICE)
    order = Order.objects.create(company=tenant_data["company"], business_unit=unit, conversation=tenant_data["conversation"], items=[{"name": "Um"}, {"name": "Dois"}])
    detail = reverse("api-order-detail", args=[tenant_data["company"].pk, order.pk])
    agent = get_user_model().objects.create_user("order-agent", password="test")
    Membership.objects.create(company=tenant_data["company"], user=agent, role=Membership.Role.AGENT)
    client.force_login(agent)
    assert client.patch(detail, {"catalog_item_id": str(item.pk)}, content_type="application/json").status_code == 403
    client.force_login(tenant_data["user"])
    assert client.patch(detail, {"catalog_item_id": str(item.pk)}, content_type="application/json").status_code == 400


@pytest.mark.django_db
@patch("saas.api.send_whatsapp_text", return_value="wamid.confirmed")
def test_human_approval_is_audited_and_not_repeatable(send, client, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.order-inbound", direction=Message.Direction.INBOUND,
        text="Quero comprar", sent_at=timezone.now(),
    )
    order = reviewed_order(tenant_data)
    client.force_login(tenant_data["user"])
    url = reverse("api-order-decision", args=[tenant_data["company"].pk, order.pk, "approve"])
    response = client.post(url)
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == Order.Status.APPROVED
    assert order.approved_by == tenant_data["user"]
    assert OrderStatusEvent.objects.filter(order=order, new_status=Order.Status.APPROVED).exists()
    assert not Message.objects.filter(conversation=order.conversation, external_id="wamid.confirmed").exists()
    assert order.customer_notice_status == Order.CustomerNoticeStatus.NOT_SENT
    assert client.post(url).status_code == 400
    send.assert_not_called()


@pytest.mark.django_db
@patch("saas.api.send_whatsapp_text", return_value="wamid.rejected")
def test_rejection_notice_uses_customer_language_without_internal_id(send, client, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.rejection-inbound", direction=Message.Direction.INBOUND,
        text="Quero comprar", sent_at=timezone.now(),
    )
    order = Order.objects.create(company=tenant_data["company"], conversation=tenant_data["conversation"])
    client.force_login(tenant_data["user"])
    url = reverse("api-order-decision", args=[tenant_data["company"].pk, order.pk, "reject"])
    response = client.post(url)

    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == Order.Status.REJECTED
    assert order.customer_notice_status == Order.CustomerNoticeStatus.SENT
    text = send.call_args.args[2]
    assert text == (
        "Oi! Conferimos o que você pediu, mas não conseguimos atender essa solicitação. "
        "Se quiser, podemos ajudar a encontrar outra opção."
    )
    assert str(order.pk) not in text
    assert "aprovar" not in text
    assert Message.objects.get(idempotency_key=f"order-decision:{order.pk}").text == text
    assert client.post(url).status_code == 400
    send.assert_called_once()


@pytest.mark.django_db
@patch("saas.merchant_checkout.send_whatsapp_text")
def test_order_approval_outside_window_keeps_decision_and_blocks_notice(send, client, tenant_data, settings):
    settings.GESTTECH_PUBLIC_URL = "https://example.test"
    settings.MERCHANT_ASAAS_ENABLED = True
    order = reviewed_order(tenant_data)
    client.force_login(tenant_data["user"])
    url = reverse("api-order-decision", args=[tenant_data["company"].pk, order.pk, "approve"])
    response = client.post(url)
    order.refresh_from_db()
    assert response.status_code == 200
    assert order.status == Order.Status.APPROVED
    assert order.customer_notice_status == Order.CustomerNoticeStatus.NOT_SENT
    ready_checkout(order)
    sent = client.post(reverse("merchant-order-checkout", args=[order.company_id, order.pk, "send"]))
    assert sent.status_code == 200
    order.refresh_from_db()
    assert order.customer_notice_status == Order.CustomerNoticeStatus.BLOCKED
    assert not Message.objects.filter(idempotency_key=f"merchant-order:{order.pk}").exists()
    send.assert_not_called()


@pytest.mark.django_db
@patch("saas.merchant_checkout.send_whatsapp_text")
def test_order_notice_definitive_failure_can_be_retried_without_new_message(send, client, tenant_data, settings):
    settings.GESTTECH_PUBLIC_URL = "https://example.test"
    settings.MERCHANT_ASAAS_ENABLED = True
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.order-retry-inbound", direction=Message.Direction.INBOUND,
        sent_at=timezone.now(),
    )
    order = reviewed_order(tenant_data)
    send.side_effect = [httpx.HTTPStatusError(
        "Meta rejected", request=httpx.Request("POST", "https://graph.facebook.com"),
        response=httpx.Response(400),
    ), "wamid.order-retry"]
    client.force_login(tenant_data["user"])
    base = [tenant_data["company"].pk, order.pk]
    assert client.post(reverse("api-order-decision", args=[*base, "approve"])).status_code == 200
    ready_checkout(order)
    first = client.post(reverse("merchant-order-checkout", args=[*base, "send"]))
    assert first.status_code == 200
    assert first.json()["notice_status"] == Order.CustomerNoticeStatus.FAILED
    retry = client.post(reverse("merchant-order-checkout", args=[*base, "send"]))
    assert retry.status_code == 200
    assert retry.json()["notice_status"] == Order.CustomerNoticeStatus.SENT
    assert Message.objects.filter(idempotency_key=f"merchant-order:{order.pk}").count() == 1
    assert Message.objects.get(idempotency_key=f"merchant-order:{order.pk}").text == send.call_args.args[2]


@pytest.mark.django_db
@patch("saas.api.send_whatsapp_text")
def test_rejected_notice_retry_updates_legacy_text_without_duplicate(send, client, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.rejection-retry-inbound", direction=Message.Direction.INBOUND,
        sent_at=timezone.now(),
    )
    order = Order.objects.create(company=tenant_data["company"], conversation=tenant_data["conversation"])
    send.side_effect = [httpx.HTTPStatusError(
        "Meta rejected", request=httpx.Request("POST", "https://graph.facebook.com"),
        response=httpx.Response(400),
    ), "wamid.rejection-retry"]
    client.force_login(tenant_data["user"])
    base = [tenant_data["company"].pk, order.pk]
    first = client.post(reverse("api-order-decision", args=[*base, "reject"]))
    assert first.json()["customer_notice_status"] == Order.CustomerNoticeStatus.FAILED
    Message.objects.filter(idempotency_key=f"order-decision:{order.pk}").update(
        text=f"Nossa equipe não conseguiu aprovar o pedido {order.pk}."
    )

    retry = client.post(reverse("api-order-decision", args=[*base, "notify"]))
    assert retry.status_code == 200
    assert retry.json()["customer_notice_status"] == Order.CustomerNoticeStatus.SENT
    text = send.call_args.args[2]
    assert str(order.pk) not in text
    assert Message.objects.get(idempotency_key=f"order-decision:{order.pk}").text == text
    assert Message.objects.filter(idempotency_key=f"order-decision:{order.pk}").count() == 1


@pytest.mark.django_db
@patch("saas.merchant_checkout.send_whatsapp_text", side_effect=httpx.TimeoutException("timeout"))
def test_order_notice_timeout_is_unknown_and_never_retried_blindly(send, client, tenant_data, settings):
    settings.GESTTECH_PUBLIC_URL = "https://example.test"
    settings.MERCHANT_ASAAS_ENABLED = True
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.order-timeout-inbound", direction=Message.Direction.INBOUND,
        sent_at=timezone.now(),
    )
    order = reviewed_order(tenant_data)
    client.force_login(tenant_data["user"])
    base = [tenant_data["company"].pk, order.pk]
    assert client.post(reverse("api-order-decision", args=[*base, "approve"])).status_code == 200
    ready_checkout(order)
    first = client.post(reverse("merchant-order-checkout", args=[*base, "send"]))
    assert first.status_code == 200
    assert first.json()["notice_status"] == Order.CustomerNoticeStatus.UNKNOWN
    retry = client.post(reverse("merchant-order-checkout", args=[*base, "send"]))
    assert retry.status_code == 400
    send.assert_called_once()


@pytest.mark.django_db
@patch("saas.api.request_coexistence_sync")
@patch("saas.api.register_cloud_api_number")
@patch("saas.api.subscribe_app_to_waba")
@patch("saas.api.verify_embedded_signup_assets")
@patch("saas.api.exchange_embedded_signup_code", return_value="customer-token")
def test_embedded_signup_accepts_coexistence_without_phone_id(exchange, verify, subscribe, register, sync, client, tenant_data, settings):
    tenant_data["number"].is_active = False
    tenant_data["number"].phone_number_id = "456"
    tenant_data["number"].save(update_fields=["is_active", "phone_number_id"])
    settings.WHATSAPP_TOKEN_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.META_APP_ID = "app-id"
    settings.META_EMBEDDED_SIGNUP_CONFIG_ID = "config-id"
    settings.WHATSAPP_APP_SECRET = "app-secret"
    verify.return_value = ({"id": "123", "name": "Empresa"}, {"id": "456", "display_phone_number": "+5511999999999"})
    sync.side_effect = ["contacts-request", "history-request"]
    client.force_login(tenant_data["user"])
    url = f"/api/v1/companies/{tenant_data['company'].pk}/whatsapp/embedded-signup/complete/"
    config = client.get(f"/api/v1/companies/{tenant_data['company'].pk}/whatsapp/embedded-signup/config/").json()
    rejected = client.post(url, {
        "code": "code", "waba_id": "123", "event": "CANCEL", "state": config["state"],
    }, content_type="application/json")
    assert rejected.status_code == 400
    assert not exchange.called
    accepted = client.post(url, {
        "code": "code", "waba_id": "123", "event": "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING",
        "state": config["state"],
    }, content_type="application/json")
    assert accepted.status_code == 201, accepted.json()
    assert accepted.json()["connection_mode"] == "coexistence"
    assert "customer-token" not in str(accepted.json())
    verify.assert_called_once_with("customer-token", "123", "", True)
    subscribe.assert_called_once_with("customer-token", "123")
    register.assert_not_called()
    assert sync.call_count == 2
    assert accepted.json()["contacts_sync_request_id"] == "contacts-request"
