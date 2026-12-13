import json
import hashlib
import hmac
from decimal import Decimal
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from saas.models import (CatalogItem, MediaAsset, MerchantCheckout, MerchantPaymentConnection,
                         MerchantWebhookEvent, Message, Order, Sale, SaleLine, SalePayment)
from saas.merchant_providers import MerchantProviderError, asaas_request, mercado_request, seal, unseal
from saas.merchant_providers import create_checkout
from saas.merchant_checkout import _sale_from_payment, reconcile_payment
from saas.order_review import prepare_lines

pytestmark = pytest.mark.django_db


def signed_mercado_event(client, payment_id="777", *, secret="test-seller-secret", event_id=555):
    timestamp = str(int(timezone.now().timestamp()))
    manifest = f"id:{payment_id};request-id:full-flow;ts:{timestamp};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return client.post(reverse("merchant-mercado-webhook") + f"?data.id={payment_id}",
                       json.dumps({"id": event_id, "type": "payment", "user_id": 123, "data": {"id": payment_id}}),
                       content_type="application/json", HTTP_X_SIGNATURE=f"ts={timestamp},v1={digest}",
                       HTTP_X_REQUEST_ID="full-flow")


@pytest.fixture
def mercado_order(client, tenant_data, merchant_settings):
    merchant_settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION = True
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "mercado_pago", "payment_method": "credit_card"}),
                        content_type="application/json").status_code == 200
    assert client.post(reverse("api-order-decision", args=[order.company_id, order.pk, "approve"])).status_code == 200
    order.refresh_from_db()
    connection = MerchantPaymentConnection.objects.create(
        company=order.company, provider="mercado_pago", state="connected", account_id="123", environment="production",
        credentials_encrypted=seal({"access_token": "test-only"}),
        webhook_token_encrypted=seal({"token": "test-seller-secret"}), webhook_id="manual",
    )
    return order, connection


def mercado_payment(checkout, **overrides):
    return {"id": 777, "collector_id": 123, "status": "approved", "live_mode": checkout.connection.environment == "production",
            "payment_type_id": "credit_card", "payment_method_id": "visa", "currency_id": "BRL",
            "transaction_amount": 250, "transaction_details": {"net_received_amount": 245},
            "external_reference": str(checkout.pk), **overrides}


@pytest.mark.parametrize("method,payment_type,payment_method", [("credit_card", "credit_card", "visa"), ("pix", "bank_transfer", "pix")])
def test_mercado_full_order_payment_finance_and_refund(
    client, mercado_order, method, payment_type, payment_method, django_capture_on_commit_callbacks,
):
    order, connection = mercado_order
    order.payment_method = method
    order.save(update_fields=["payment_method"])
    endpoint = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "link"])

    def preference(_connection, verb, path, *, payload):
        assert _connection == connection and verb == "POST" and path == "/checkout/preferences"
        assert len(payload["items"]) == 2
        assert sum(Decimal(str(item["unit_price"])) for item in payload["items"]) == order.total
        assert payload["notification_url"].endswith("/api/webhooks/merchant/mercado-pago/")
        return {"id": "preference-full-flow", "external_reference": payload["external_reference"],
                "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=test",
                "sandbox_init_point": "https://sandbox.mercadopago.com.br/checkout/v1/redirect?pref_id=test"}

    with patch("saas.merchant_providers.mercado_request", side_effect=preference) as create, \
         patch("saas.events._publisher"), django_capture_on_commit_callbacks(execute=True):
        first, second = client.post(endpoint), client.post(endpoint)
    assert first.status_code == second.status_code == 200
    assert create.call_count == 1
    assert first.json()["checkout_url"] == second.json()["checkout_url"]
    checkout = MerchantCheckout.objects.get(order=order)
    public_url = reverse("merchant-public-checkout", args=[checkout.public_token])
    public = client.get(public_url).json()
    assert len(public["items"]) == 2 and public["status"] == "ready"
    assert Decimal(public["items"][1]["quantity"]) == 2
    assert not Sale.objects.filter(order=order).exists()
    with patch("saas.merchant_checkout.send_whatsapp_text", return_value="test-message") as send:
        send_url = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "send"])
        assert client.post(send_url).status_code == client.post(send_url).status_code == 200
    assert send.call_count == 1
    assert first.json()["checkout_url"] in send.call_args.args[2]

    payment = mercado_payment(checkout, payment_type_id=payment_type, payment_method_id=payment_method)
    with patch("saas.merchant_api.mercado_request", return_value=payment), \
         patch("saas.merchant_checkout.mercado_request", return_value=payment), \
         patch("saas.events._publisher") as publisher, django_capture_on_commit_callbacks(execute=True):
        assert signed_mercado_event(client).status_code == 200
        assert signed_mercado_event(client).status_code == 200
    assert any(json.loads(call.args[1]) == {"kind": "sale"} for call in publisher.return_value.publish.call_args_list)
    assert Sale.objects.filter(order=order).count() == 1
    assert SaleLine.objects.filter(sale__order=order).count() == 2
    assert SalePayment.objects.get(sale__order=order).amount == order.total
    assert client.get(public_url).json()["status"] == "paid"
    assert client.get(public_url).json()["provider_url"] == ""
    finance_url = reverse("api-finance-dashboard", args=[order.company_id])
    dashboard = client.get(finance_url).json()
    assert dashboard["confirmed_sales"] == 1
    assert dashboard["by_gateway"][0]["label"] == "Mercado Pago"
    assert dashboard["received_net"] == "250.00"
    assert dashboard["received_after_known_fees"] == "245.00"
    assert dashboard["order_payment_conversion"]["paid"] == 1
    assert dashboard["orders_awaiting_payment"] == 0

    refund = {**payment, "status": "refunded"}
    with patch("saas.merchant_api.mercado_request", return_value=refund), \
         patch("saas.merchant_checkout.mercado_request", return_value=refund), \
         patch("saas.events._publisher"), django_capture_on_commit_callbacks(execute=True):
        assert signed_mercado_event(client, event_id=556).status_code == 200
        assert signed_mercado_event(client, event_id=556).status_code == 200
    assert SalePayment.objects.filter(sale__order=order, kind="refund").count() == 1
    assert Sale.objects.get(order=order).status == "cancelled"
    assert client.get(public_url).json()["status"] == "refunded"
    dashboard = client.get(finance_url).json()
    assert dashboard["confirmed_sales"] == 0
    assert dashboard["received_net"] == "0.00"
    assert dashboard["refunds"] == "250.00"


@pytest.mark.parametrize("overrides,expected_status", [
    ({"status": "pending"}, 200), ({"status": "rejected"}, 200),
    ({"transaction_amount": 249}, 503), ({"currency_id": "USD"}, 503),
    ({"external_reference": "outside-crm"}, 200), ({"external_reference": None}, 200),
    ({"collector_id": 999}, 403), ({"id": 778}, 503),
])
def test_mercado_invalid_or_unpaid_event_never_creates_sale(client, mercado_order, overrides, expected_status):
    order, connection = mercado_order
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = mercado_payment(checkout, **overrides)
    with patch("saas.merchant_api.mercado_request", return_value=payment), \
         patch("saas.merchant_checkout.mercado_request", return_value=payment):
        assert signed_mercado_event(client).status_code == expected_status
    assert not Sale.objects.filter(order=order).exists()
    assert not SalePayment.objects.exists()


def test_status_searches_by_checkout_and_verifies_individual_payment(client, mercado_order, tenant_data):
    order, connection = mercado_order
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    url = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "status"])
    payment = mercado_payment(checkout)
    with patch("saas.merchant_checkout.mercado_request") as provider:
        client.force_login(tenant_data["other"])
        assert client.post(url).status_code == 404
        provider.assert_not_called()
        client.force_login(tenant_data["user"])
        provider.side_effect = [{"results": []}, {"results": [payment]}, {**payment, "transaction_amount": 1},
                                {"results": [payment]}, payment, payment]
        assert client.post(url).json()["checkout_state"] == "ready"
        assert provider.call_args.kwargs["params"]["external_reference"] == str(checkout.pk)
        assert provider.call_args.args == (connection, "GET", "/v1/payments/search")
        assert client.post(url).status_code == 400
        assert not Sale.objects.exists()
        assert client.post(url).json()["checkout_state"] == "paid"
        assert client.post(url).json()["checkout_state"] == "paid"
        provider.assert_called_with(connection, "GET", "/v1/payments/777")
    assert SalePayment.objects.get(sale__order=order).amount == order.total


@pytest.mark.parametrize("extra", [{"collector_id": 456}, {"external_reference": "other"}, {"id": 778}])
def test_status_rejects_wrong_seller_reference_and_multiple_approvals(client, mercado_order, extra):
    order, connection = mercado_order
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    url = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "status"])
    result = {"results": [mercado_payment(checkout), mercado_payment(checkout, **extra)]}
    with patch("saas.merchant_checkout.mercado_request", return_value=result) as provider:
        assert client.post(url).status_code == 400
    assert provider.call_count == 1
    assert not Sale.objects.exists()


def test_sandbox_payments_never_enter_real_finance_or_send_confirmation(client, mercado_order):
    order, connection = mercado_order
    connection.environment = "sandbox"
    connection.send_payment_confirmation = True
    connection.save()
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = mercado_payment(checkout)
    assert client.get(reverse("merchant-public-checkout", args=[checkout.public_token])).json()["environment"] == "sandbox"
    with patch("saas.merchant_checkout.mercado_request", return_value=payment), \
         patch("saas.merchant_checkout.send_payment_confirmation") as send:
        assert reconcile_payment(checkout, "777")
    checkout.refresh_from_db()
    assert checkout.state == "paid"
    send.assert_not_called()
    assert not Sale.objects.exists()
    finance = client.get(reverse("api-finance-dashboard", args=[order.company_id])).json()
    assert finance["order_payment_conversion"]["paid"] == 0
    assert finance["received_net"] == "0.00"
    with patch("saas.merchant_checkout.mercado_request", return_value={**payment, "status": "refunded"}):
        assert reconcile_payment(checkout, "777")
    checkout.refresh_from_db()
    assert checkout.state == "refunded"


def test_checkout_logo_direct_upload_is_scoped_and_does_not_enable_ai(client, mercado_order, tenant_data, tmp_path, settings):
    import base64
    settings.MEDIA_ROOT = tmp_path
    settings.STORAGES = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}}
    order, connection = mercado_order
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    url = reverse("merchant-branding", args=[order.company_id])
    logo_url = reverse("merchant-public-logo", args=[checkout.public_token])
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS6sAAAAASUVORK5CYII=")
    def upload(data):
        return client.post(url, {"file": SimpleUploadedFile("marca.png", data, content_type="image/png")})
    client.force_login(tenant_data["other"])
    assert upload(png).status_code == 404
    client.force_login(tenant_data["user"])
    assert upload(b"<svg/>").status_code == 400
    assert upload(png + bytes(2 * 1024 * 1024)).status_code == 400
    assert client.get(logo_url).status_code == 404
    response = upload(png)
    assert response.status_code == 201, response.content
    logo = MediaAsset.objects.get(pk=response.json()["checkout_logo_asset_id"], company=order.company)
    assert not logo.allow_ai_send and logo.status == "ready" and logo.embedding is None
    assert b"".join(client.get(logo_url).streaming_content) == png
    assert client.post(reverse("merchant-connections", args=[order.company_id]),
                       {"action": "branding", "checkout_logo_asset_id": ""}).status_code == 200
    assert client.get(logo_url).status_code == 404


def test_mercado_second_payment_is_not_silently_ignored(client, mercado_order):
    order, connection = mercado_order
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    with patch("saas.merchant_checkout.mercado_request", return_value=mercado_payment(checkout)):
        assert reconcile_payment(checkout, "777")
    with patch("saas.merchant_checkout.mercado_request", return_value=mercado_payment(checkout, id=778)):
        with pytest.raises(MerchantProviderError, match="Outro pagamento"):
            reconcile_payment(checkout, "778")
    assert SalePayment.objects.filter(sale__order=order).count() == 1


def test_mercado_signature_with_huge_timestamp_returns_forbidden(client, mercado_order):
    response = client.post(reverse("merchant-mercado-webhook") + "?data.id=777",
                           json.dumps({"type": "payment", "user_id": 123, "data": {"id": "777"}}),
                           content_type="application/json", HTTP_X_REQUEST_ID="huge-timestamp",
                           HTTP_X_SIGNATURE=f"ts={'9' * 5000},v1={'a' * 64}")
    assert response.status_code == 403


def test_same_seller_in_two_companies_routes_to_checkout_owner(client, mercado_order, tenant_data):
    order, connection = mercado_order
    other_connection = MerchantPaymentConnection.objects.create(
        company=tenant_data["company_b"], provider="mercado_pago", state="connected", account_id="123",
        webhook_token_encrypted=seal({"token": "test-seller-secret"}),
    )
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = mercado_payment(checkout)
    with patch("saas.merchant_api.MerchantPaymentConnection.objects.filter", return_value=[other_connection, connection]), \
         patch("saas.merchant_api.mercado_request", return_value=payment), \
         patch("saas.merchant_checkout.mercado_request", return_value=payment):
        assert signed_mercado_event(client).status_code == 200
    assert Sale.objects.get(order=order).company_id == order.company_id
    assert not Sale.objects.filter(company=tenant_data["company_b"]).exists()
    assert MerchantWebhookEvent.objects.get(event_id="555").connection_id == connection.pk


def test_mercado_bank_transfer_other_than_pix_requires_review(client, mercado_order):
    order, connection = mercado_order
    order.payment_method = "pix"
    order.save(update_fields=["payment_method"])
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = mercado_payment(checkout, payment_type_id="bank_transfer", payment_method_id="other-transfer")
    with patch("saas.merchant_checkout.mercado_request", return_value=payment):
        with pytest.raises(MerchantProviderError, match="Forma de pagamento divergente"):
            reconcile_payment(checkout, "777")
    assert not Sale.objects.filter(order=order).exists()


@pytest.fixture
def merchant_settings(settings):
    settings.MERCHANT_CREDENTIAL_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.GESTTECH_PUBLIC_URL = "https://example.test"
    settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION = False
    settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION = False
    settings.MERCHANT_ASAAS_ENABLED = True
    return settings


def test_merchant_asaas_is_disabled_without_affecting_existing_records(client, tenant_data, merchant_settings):
    merchant_settings.MERCHANT_ASAAS_ENABLED = False
    company = tenant_data["company"]
    connection = MerchantPaymentConnection.objects.create(company=company, provider="asaas", state="connected")
    client.force_login(tenant_data["user"])
    integrations = reverse("merchant-connections", args=[company.pk])
    assert client.get(integrations).json() == []
    with patch("saas.merchant_api.asaas_request") as provider:
        response = client.post(integrations, json.dumps({"provider": "asaas", "action": "test"}), content_type="application/json")
    assert response.status_code == 400
    provider.assert_not_called()
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    merchant_settings.MERCHANT_ASAAS_ENABLED = False
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "asaas", "payment_method": "pix"}), content_type="application/json").status_code == 400
    order.payment_provider = "asaas"
    order.payment_method = "pix"
    order.status = Order.Status.APPROVED
    order.items, order.subtotal = prepare_lines(order, lines)
    order.total = order.subtotal
    order.save(update_fields=["payment_provider", "payment_method", "status", "items", "subtotal", "total"])
    assert client.post(reverse("merchant-order-checkout", args=[company.pk, order.pk, "link"])).status_code == 400
    assert MerchantCheckout.objects.filter(order=order).count() == 0
    assert MerchantPaymentConnection.objects.get(pk=connection.pk).state == "connected"


def reviewed_order(client, tenant_data, merchant_settings):
    company = tenant_data["company"]
    unit = company.business_units.get(is_default=True)
    product = CatalogItem.objects.create(company=company, business_unit=unit, name="Produto", kind="product", sale_price="90.00")
    service = CatalogItem.objects.create(company=company, business_unit=unit, name="Serviço", kind="service", sale_price="80.00")
    source = Message.objects.create(company=company, conversation=tenant_data["conversation"], external_id="merchant-inbound",
                                    direction="in", text="Quero o produto e dois serviços")
    order = Order.objects.create(company=company, business_unit=unit, conversation=tenant_data["conversation"], source_message=source,
                                 items=[{"catalog_item_id": str(product.pk), "name": "Produto", "source": "ai",
                                         "evidence_message_id": source.pk, "evidence_text": "Quero o produto", "reviewed": False}])
    client.force_login(tenant_data["user"])
    url = reverse("api-order-detail", args=[company.pk, order.pk])
    lines = [
        {"catalog_item_id": str(product.pk), "quantity": "1", "unit_price": "90.00", "discount_amount": "0", "surcharge_amount": "0",
         "source": "ai", "evidence_message_id": source.pk, "evidence_text": "Quero o produto", "reviewed": True},
        {"catalog_item_id": str(service.pk), "quantity": "2", "unit_price": "80.00", "discount_amount": "0", "surcharge_amount": "0",
         "source": "human", "reviewed": True},
    ]
    return order, url, lines


def test_evidence_is_real_and_each_line_needs_human_review(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    payload = {"items": lines, "payment_provider": "asaas", "payment_method": "pix"}
    assert client.patch(url, json.dumps({**payload, "items": [{**lines[0], "evidence_text": "inventado"}, lines[1]]}), content_type="application/json").status_code == 400
    assert client.patch(url, json.dumps({**payload, "items": [{**lines[0], "reviewed": False}, lines[1]]}), content_type="application/json").status_code == 400
    response = client.patch(url, json.dumps(payload), content_type="application/json")
    assert response.status_code == 200, response.content
    assert response.json()["total"] == "250.00"
    assert len(response.json()["items"]) == 2
    approve = reverse("api-order-decision", args=[order.company_id, order.pk, "approve"])
    with patch("saas.api._send_order_decision_notice") as send:
        assert client.post(approve).status_code == 200
    send.assert_not_called()
    order.refresh_from_db()
    assert order.status == Order.Status.APPROVED
    assert MerchantCheckout.objects.count() == 0


def test_checkout_reuses_charge_and_webhook_creates_one_sale(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "asaas", "payment_method": "pix"}), content_type="application/json").status_code == 200
    assert client.post(reverse("api-order-decision", args=[order.company_id, order.pk, "approve"])).status_code == 200
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="asaas", state="connected",
                                                           credentials_encrypted=seal({"api_key": "sandbox-test"}),
                                                           webhook_token_encrypted=seal({"token": "test-webhook-token"}), webhook_id="hook-1")
    endpoint = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "link"])
    with patch("saas.merchant_checkout.create_checkout", return_value=("link-1", "https://sandbox.asaas.com/c/link-1")) as create:
        first = client.post(endpoint)
        second = client.post(endpoint)
    assert first.status_code == second.status_code == 200
    assert create.call_count == 1
    checkout = MerchantCheckout.objects.get(order=order)
    assert checkout.connection == connection
    status_endpoint = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "status"])
    with patch("saas.merchant_checkout.asaas_request", return_value={"data": [], "hasMore": False}):
        assert client.post(status_endpoint).json()["checkout_state"] == "ready"
    public = client.get(reverse("merchant-public-checkout", args=[checkout.public_token]))
    assert public.status_code == 200
    assert "evidence_text" not in public.json()["items"][0]
    assert public.json()["logo_url"] == ""
    assert client.get(reverse("merchant-public-item-image", args=[checkout.public_token, lines[0]["catalog_item_id"]])).status_code == 404
    assert client.get(reverse("merchant-public-logo", args=[checkout.public_token])).status_code == 404
    webhook_url = reverse("merchant-asaas-webhook", args=[connection.pk])
    body = {"id": "event-1", "event": "CHECKOUT_PAID", "checkout": {"id": "link-1", "status": "PAID"}}
    payment = {"id": "pay_1", "checkoutSession": "link-1", "billingType": "PIX", "status": "CONFIRMED",
               "value": 250, "netValue": 245}
    with patch("saas.merchant_checkout.asaas_request", return_value={"data": [{**payment, "value": 249}], "hasMore": False}):
        assert client.post(webhook_url, json.dumps(body), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 503
    assert MerchantWebhookEvent.objects.count() == 0
    with patch("saas.merchant_checkout.asaas_request", return_value={"data": [payment], "hasMore": False}) as provider:
        forbidden = client.post(webhook_url, json.dumps(body), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="wrong")
        assert forbidden.status_code == 403
        assert client.post(webhook_url, json.dumps(body), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 200
        assert client.post(webhook_url, json.dumps(body), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 200
    assert provider.call_count == 1
    assert MerchantWebhookEvent.objects.count() == 1
    assert Sale.objects.filter(order=order).count() == 1
    assert SaleLine.objects.filter(sale__order=order).count() == 2
    assert SalePayment.objects.get(sale__order=order).fee_amount == 5
    dashboard = client.get(reverse("api-finance-dashboard", args=[order.company_id])).json()
    assert dashboard["confirmed_sales"] == 1
    assert dashboard["by_gateway"][0]["label"] == "Asaas"
    assert dashboard["received_after_known_fees"] == "245.00"
    assert dashboard["order_payment_conversion"]["paid"] == 1
    refund_event = {"id": "event-2", "event": "PAYMENT_REFUNDED", "payment": {"id": "pay_1", "checkoutSession": "link-1"}}
    with patch("saas.merchant_checkout.asaas_request", return_value={"data": [{**payment, "status": "REFUNDED"}], "hasMore": False}):
        assert client.post(webhook_url, json.dumps(refund_event), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 200
        assert client.post(webhook_url, json.dumps(refund_event), content_type="application/json", HTTP_ASAAS_ACCESS_TOKEN="test-webhook-token").status_code == 200
    assert SalePayment.objects.filter(sale__order=order, kind="refund").count() == 1
    assert Sale.objects.get(order=order).status == Sale.Status.CANCELLED
    checkout.refresh_from_db()
    assert checkout.state == MerchantCheckout.State.REFUNDED
    dashboard = client.get(reverse("api-finance-dashboard", args=[order.company_id])).json()
    assert dashboard["refunds"] == "250.00"
    assert dashboard["confirmed_sales"] == 0


def test_existing_manual_sale_blocks_merchant_reconciliation(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "asaas", "payment_method": "pix"}), content_type="application/json").status_code == 200
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="asaas", state="connected")
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=Decimal("250.00"))
    Sale.objects.create(company=order.company, business_unit=order.business_unit,
                        contact=order.conversation.contact, order=order, sold_at=timezone.now(),
                        subtotal=Decimal("250.00"), total=Decimal("250.00"),
                        idempotency_key="manual-sale", payload_hash="manual-sale")
    with pytest.raises(MerchantProviderError, match="outra venda"):
        _sale_from_payment(checkout, [("pay_1", Decimal("250.00"), "PIX", None)])
    assert SalePayment.objects.count() == 0


def test_financial_credentials_are_encrypted_and_company_scoped(client, tenant_data, merchant_settings):
    encrypted = seal({"api_key": "customer-key"})
    assert "customer-key" not in encrypted
    assert unseal(encrypted)["api_key"] == "customer-key"
    connection = MerchantPaymentConnection.objects.create(company=tenant_data["company_b"], provider="asaas", state="connected",
                                                           credentials_encrypted=encrypted, credentials_hint="••••test")
    client.force_login(tenant_data["user"])
    response = client.get(reverse("merchant-connections", args=[tenant_data["company"].pk]))
    assert response.status_code == 200 and response.json() == []
    assert str(connection.pk) not in response.content.decode()
    assert "customer-key" not in response.content.decode()


def test_checkout_branding_uses_only_company_image(client, tenant_data, merchant_settings):
    company = tenant_data["company"]
    client.force_login(tenant_data["user"])
    foreign = MediaAsset.objects.create(company=tenant_data["company_b"], name="Outra marca", description="",
                                        file="other-logo.png", file_type="image", mime_type="image/png", size=100,
                                        status="ready")
    logo = MediaAsset.objects.create(company=company, name="Minha marca", description="", file="logo.png",
                                     file_type="image", mime_type="image/png", size=100, status="ready")
    endpoint = reverse("merchant-connections", args=[company.pk])
    assert client.post(endpoint, json.dumps({"action": "branding", "checkout_logo_asset_id": str(foreign.pk)}),
                       content_type="application/json").status_code == 400
    assert client.post(endpoint, json.dumps({"action": "branding", "checkout_logo_asset_id": str(logo.pk)}),
                       content_type="application/json").status_code == 200
    assert client.get(reverse("merchant-branding", args=[company.pk])).json()["checkout_logo_asset_id"] == str(logo.pk)


def test_mercado_checkout_allocates_order_discount_without_negative_items(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "discount_amount": "20.00", "payment_provider": "mercado_pago",
                                         "payment_method": "pix"}), content_type="application/json").status_code == 200
    order.refresh_from_db()
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="mercado_pago", state="connected", account_id="123")
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total)
    response = {"id": "pref-1", "external_reference": str(checkout.pk),
                "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-1"}
    with patch("saas.merchant_providers.mercado_request", return_value=response) as provider:
        reference, link = create_checkout(checkout)
    assert reference == "pref-1" and link.startswith("https://www.mercadopago.com.br/")
    items = provider.call_args.kwargs["payload"]["items"]
    assert sum(Decimal(str(item["unit_price"])) for item in items) == Decimal("230.00")
    assert all(item["unit_price"] > 0 for item in items)


def test_mercado_webhook_requires_signed_payment_and_seller(client, tenant_data, merchant_settings):
    merchant_settings.MERCADO_PAGO_WEBHOOK_SECRET = "test-signature-only"
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "mercado_pago", "payment_method": "pix"}),
                        content_type="application/json").status_code == 200
    order.refresh_from_db()
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="mercado_pago", state="connected", account_id="123")
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    body = {"id": 555, "type": "payment", "user_id": 123, "data": {"id": "777"}}
    endpoint = reverse("merchant-mercado-webhook") + "?data.id=777"
    assert client.post(endpoint, json.dumps(body), content_type="application/json").status_code == 403
    timestamp = str(int(timezone.now().timestamp()))
    manifest = f"id:777;request-id:req-1;ts:{timestamp};"
    digest = hmac.new(merchant_settings.MERCADO_PAGO_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    with patch("saas.merchant_api.mercado_request", return_value={"collector_id": "123", "external_reference": str(checkout.pk)}), \
         patch("saas.merchant_api.reconcile_payment", return_value=True) as reconcile:
        response = client.post(endpoint, json.dumps(body), content_type="application/json",
                               HTTP_X_SIGNATURE=f"ts={timestamp},v1={digest}", HTTP_X_REQUEST_ID="req-1")
    assert response.status_code == 200
    reconcile.assert_called_once_with(checkout, "777")


def test_mercado_payment_method_mismatch_requires_manual_review(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "mercado_pago", "payment_method": "pix"}),
                        content_type="application/json").status_code == 200
    order.refresh_from_db()
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="mercado_pago", state="connected", account_id="123")
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = {"id": 777, "collector_id": 123, "status": "approved", "live_mode": False, "payment_type_id": "account_money",
               "transaction_amount": 250, "external_reference": str(checkout.pk)}
    with patch("saas.merchant_checkout.mercado_request", return_value=payment):
        with pytest.raises(MerchantProviderError, match="Forma de pagamento divergente"):
            reconcile_payment(checkout, "777")
    checkout.refresh_from_db()
    assert checkout.state == MerchantCheckout.State.REVIEW
    assert not Sale.objects.filter(order=order).exists()


def test_mercado_payment_environment_mismatch_requires_manual_review(client, tenant_data, merchant_settings):
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "mercado_pago", "payment_method": "pix"}),
                        content_type="application/json").status_code == 200
    order.refresh_from_db()
    connection = MerchantPaymentConnection.objects.create(company=order.company, provider="mercado_pago", state="connected",
                                                          account_id="123", environment="sandbox")
    checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total, state="ready")
    payment = {"id": 777, "collector_id": 123, "status": "approved", "live_mode": True,
               "payment_type_id": "bank_transfer", "transaction_amount": str(order.total),
               "external_reference": str(checkout.pk)}
    with patch("saas.merchant_checkout.mercado_request", return_value=payment):
        with pytest.raises(MerchantProviderError, match="Ambiente do pagamento divergente"):
            reconcile_payment(checkout, "777")
    checkout.refresh_from_db()
    assert checkout.state == MerchantCheckout.State.REVIEW
    assert not Sale.objects.filter(order=order).exists()


def test_company_can_connect_own_mercado_production_token_without_exposing_it(client, tenant_data, merchant_settings):
    company = tenant_data["company"]
    client.force_login(tenant_data["user"])
    endpoint = reverse("merchant-connections", args=[company.pk])
    token = "APP_USR-" + "p" * 32
    webhook_secret = "private-signature-" + "s" * 32
    payload = {"provider": "mercado_pago", "action": "connect", "environment": "production",
               "access_token": token, "webhook_secret": webhook_secret}
    with patch("saas.merchant_api.mercado_request") as provider:
        assert client.post(endpoint, json.dumps(payload), content_type="application/json").status_code == 400
        provider.assert_not_called()
        merchant_settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION = True
        provider.return_value = {"id": 123456, "email": "seller@testuser.com", "tags": ["test_user"]}
        assert client.post(endpoint, json.dumps(payload), content_type="application/json").status_code == 400
        provider.return_value = {"id": 123456, "nickname": "Minha loja"}
        response = client.post(endpoint, json.dumps(payload), content_type="application/json")
    assert response.status_code == 200, response.content
    assert response.json()["state"] == "connected"
    assert response.json()["account_id"] == "123456"
    assert response.json()["credential_hint"].endswith("pppp")
    assert token not in response.content.decode() and webhook_secret not in response.content.decode()
    connection = MerchantPaymentConnection.objects.get(company=company, provider="mercado_pago")
    assert token not in connection.credentials_encrypted
    assert webhook_secret not in connection.webhook_token_encrypted
    assert unseal(connection.credentials_encrypted)["access_token"] == token
    assert unseal(connection.webhook_token_encrypted)["token"] == webhook_secret


def test_mercado_sandbox_rejects_production_identity_and_revalidation_mismatch(client, tenant_data, merchant_settings):
    company = tenant_data["company"]
    client.force_login(tenant_data["user"])
    endpoint = reverse("merchant-connections", args=[company.pk])
    payload = {"provider": "mercado_pago", "action": "connect", "environment": "sandbox",
               "access_token": "APP_USR-" + "s" * 32, "webhook_secret": "signature-" + "s" * 32}
    with patch("saas.merchant_api.mercado_request", return_value={"id": 123, "email": "seller@example.com", "tags": []}):
        assert client.post(endpoint, json.dumps(payload), content_type="application/json").status_code == 400
    assert not MerchantPaymentConnection.objects.filter(company=company).exists()
    with patch("saas.merchant_api.mercado_request", return_value={"id": 123, "email": "seller@testuser.com", "tags": ["test_user"]}):
        assert client.post(endpoint, json.dumps(payload), content_type="application/json").status_code == 200
    connection = MerchantPaymentConnection.objects.get(company=company, provider="mercado_pago")
    with patch("saas.merchant_api.mercado_request", return_value={"id": 123, "email": "seller@example.com", "tags": []}):
        assert client.post(endpoint, json.dumps({"provider": "mercado_pago", "action": "test"}), content_type="application/json").status_code == 400
    connection.refresh_from_db()
    assert connection.state == MerchantPaymentConnection.State.REVIEW


def test_production_credentials_can_be_validated_without_creating_a_charge(client, tenant_data, merchant_settings):
    merchant_settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION = True
    order, url, lines = reviewed_order(client, tenant_data, merchant_settings)
    assert client.patch(url, json.dumps({"items": lines, "payment_provider": "mercado_pago", "payment_method": "pix"}),
                        content_type="application/json").status_code == 200
    assert client.post(reverse("api-order-decision", args=[order.company_id, order.pk, "approve"])).status_code == 200
    connection = MerchantPaymentConnection.objects.create(
        company=order.company, provider="mercado_pago", environment="production", state="connected",
        account_id="123", credentials_encrypted=seal({"access_token": "APP_USR-production-test"}),
        webhook_token_encrypted=seal({"token": "webhook-secret"}), webhook_id="manual",
    )
    endpoint = reverse("merchant-order-checkout", args=[order.company_id, order.pk, "link"])
    with patch("saas.merchant_checkout.create_checkout") as create:
        assert client.post(endpoint).status_code == 400
        create.assert_not_called()
    assert not MerchantCheckout.objects.filter(order=order).exists()
    with pytest.raises(MerchantProviderError, match="Cobranças reais ainda não habilitadas"):
        mercado_request(connection, "POST", "/checkout/preferences", payload={})
    asaas = MerchantPaymentConnection.objects.create(
        company=order.company, provider="asaas", environment="production", state="connected",
        credentials_encrypted=seal({"api_key": "production-test"}),
    )
    with pytest.raises(MerchantProviderError, match="Cobranças reais ainda não habilitadas"):
        asaas_request(asaas, "POST", "/checkouts", payload={})


def test_manual_mercado_webhook_uses_seller_secret_not_platform_secret(client, tenant_data, merchant_settings):
    merchant_settings.MERCADO_PAGO_WEBHOOK_SECRET = "platform-secret-unused"
    company = tenant_data["company"]
    connection = MerchantPaymentConnection.objects.create(company=company, provider="mercado_pago", state="connected",
        account_id="123", environment="production", webhook_id="manual",
        webhook_token_encrypted=seal({"token": "seller-webhook-secret"}))
    endpoint = reverse("merchant-mercado-webhook") + "?data.id=777"
    body = {"id": 555, "type": "payment", "user_id": 123, "data": {"id": "777"}}
    timestamp = str(int(timezone.now().timestamp()))
    manifest = f"id:777;request-id:req-1;ts:{timestamp};"
    wrong = hmac.new(merchant_settings.MERCADO_PAGO_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    assert client.post(endpoint, json.dumps(body), content_type="application/json",
                       HTTP_X_SIGNATURE=f"ts={timestamp},v1={wrong}", HTTP_X_REQUEST_ID="req-1").status_code == 403
    correct = hmac.new(b"seller-webhook-secret", manifest.encode(), hashlib.sha256).hexdigest()
    with patch("saas.merchant_api.mercado_request", return_value={"collector_id": "123"}) as provider:
        response = client.post(endpoint, json.dumps(body), content_type="application/json",
                               HTTP_X_SIGNATURE=f"ts={timestamp},v1={correct}", HTTP_X_REQUEST_ID="req-1")
    assert response.status_code == 200
    provider.assert_called_once_with(connection, "GET", "/v1/payments/777")
