import hashlib
import hmac
import uuid
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from saas.merchant_providers import MerchantProviderError, seal
from saas.models import (BusinessUnit, CatalogItem, CatalogPurchase, Contact, Conversation, MediaAsset,
                         Membership, MerchantPaymentConnection, Sale, SalePayment)

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop(tenant_data, settings):
    settings.GESTTECH_PUBLIC_URL = "https://example.test"
    settings.MERCHANT_CREDENTIAL_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION = True
    cache.delete("throttle_catalog_purchase_127.0.0.1")
    company = tenant_data["company"]
    unit = company.business_units.get(is_default=True)
    product = CatalogItem.objects.create(company=company, business_unit=unit, name="Café", kind="product",
                                         price_mode="fixed", sale_price="20.00", promotional_price="15.00",
                                         unit_cost="8.00", internal_notes="privado", variants=["Fino", "Médio"])
    service = CatalogItem.objects.create(company=company, business_unit=unit, name="Oficina", kind="service",
                                         price_mode="fixed", sale_price="100.00")
    seller = MerchantPaymentConnection.objects.create(company=company, provider="mercado_pago", state="connected",
        environment="production", account_id="123", credentials_encrypted=seal({"access_token": "test-only"}),
        webhook_token_encrypted=seal({"token": "seller-test"}), send_payment_confirmation=True)
    admin, guest = APIClient(), APIClient()
    admin.force_authenticate(user=tenant_data["user"])
    links = reverse("catalog-links", args=[company.pk])
    token = admin.post(links, {"item_id": None}, format="json").json()["token"]
    catalog = reverse("public-catalog", args=[token])
    checkout = reverse("catalog-checkout", args=[token])
    cart = {"request_id": str(uuid.uuid4()), "method": "credit_card", "environment": "production",
            "name": "Comprador Teste", "phone": "11999990000",
            "items": [{"id": str(product.pk), "quantity": 2, "variant": "Fino", "expected_price": "15.00"},
                      {"id": str(service.pk), "quantity": 1, "expected_price": "100.00"}]}
    return locals()


def preference(connection, method, path, *, payload):
    assert path == "/checkout/preferences" and method == "POST"
    assert payload["back_urls"]["success"].startswith("https://example.test/compra/")
    assert payload["notification_url"].endswith("/webhooks/merchant/mercado-pago/")
    assert [(i["quantity"], i["unit_price"]) for i in payload["items"]] == [(2, 15), (1, 100)]
    return {"external_reference": payload["external_reference"], "id": "pref",
            "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=test"}


def test_public_and_individual_catalog_links_are_revocable_and_scoped(shop, tenant_data):
    s = shop
    guest, admin, links = s["guest"], s["admin"], s["links"]
    assert guest.get(links).status_code in {401, 403}
    other = APIClient()
    other.force_authenticate(user=tenant_data["other"])
    assert other.get(links).status_code == 404
    Membership.objects.create(company=s["company"], user=tenant_data["other"], role="agent")
    assert other.post(links, {"item_id": None}, format="json").status_code == 403
    assert admin.post(links, {}, format="json").status_code == 400
    assert admin.post(links, {"item_id": None}, format="json").json()["token"] == s["token"]
    result = guest.get(s["catalog"]).json()
    assert len(result["items"]) == 2 and result["items"][0]["price"] == "15.00"
    assert not {"internal_notes", "unit_cost", "sku", "account_id"} & result["items"][0].keys()
    photo = MediaAsset.objects.create(company=tenant_data["company_b"], file_type="image", status="ready",
                                     mime_type="image/png", file="hidden.png", size=30)
    s["product"].media_assets.add(photo)
    single = admin.post(links, {"item_id": str(s["product"].pk)}, format="json").json()["token"]
    view = reverse("public-catalog", args=[single])
    one = guest.get(view).json()
    assert one["single"] and len(one["items"]) == 1 and not one["items"][0]["image_url"]
    assert guest.get(reverse("catalog-image", args=[single, s["service"].pk])).status_code == 404
    assert guest.post(reverse("catalog-checkout", args=[single]), s["cart"], format="json").status_code == 400
    assert admin.delete(links + "?token=" + single).status_code == 204
    assert guest.get(view).status_code == 404
    assert guest.get(s["catalog"]).status_code == 200
    assert admin.post(links, {"item_id": str(s["product"].pk)}, format="json").json()["token"] != single
    s["company"].archived_at = timezone.now()
    s["company"].save()
    assert guest.get(s["catalog"]).status_code == 404


@pytest.mark.parametrize("mode", ["quote", "from", "inactive", "unit", "variant", "price", "foreign", "count", "production_off"])
def test_invalid_guest_checkout_does_not_touch_mercado_pago(shop, mode, settings, tenant_data):
    s = shop
    product, cart = s["product"], s["cart"]
    if mode in {"quote", "from"}:
        product.price_mode = mode
    if mode == "inactive":
        product.is_active = False
    if mode == "unit":
        product.business_unit = BusinessUnit.objects.create(company=s["company"], name="Nova", slug="nova")
    if mode == "variant":
        cart["items"][0]["variant"] = "inventada"
    if mode == "price":
        product.promotional_price = "19.00"
    if mode == "foreign":
        product.company = tenant_data["company_b"]
        product.business_unit = product.company.business_units.get(is_default=True)
    if mode == "count":
        cart["items"][0]["quantity"] = -1
    if mode == "production_off":
        settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION = False
    product.save()
    with patch("saas.merchant_providers.mercado_request") as mp:
        assert s["guest"].post(s["checkout"], cart, format="json").status_code == 400
        mp.assert_not_called()
    assert not CatalogPurchase.objects.exists()


def notify(guest, payment):
    timestamp = str(int(timezone.now().timestamp()))
    signature = hmac.new(b"seller-test", f"id:777;request-id:cat;ts:{timestamp};".encode(), hashlib.sha256).hexdigest()
    with patch("saas.merchant_api.mercado_request", return_value=payment), \
         patch("saas.merchant_checkout.mercado_request", return_value=payment):
        return guest.post(reverse("merchant-mercado-webhook") + "?data.id=777",
                          {"id": 981, "user_id": 123, "type": "payment", "data": {"id": "777"}}, format="json",
                          HTTP_X_SIGNATURE=f"ts={timestamp},v1={signature}", HTTP_X_REQUEST_ID="cat")


@pytest.mark.parametrize("method", ["credit_card", "pix"])
def test_confirmed_purchase_to_sale_and_refund(shop, method):
    s = shop
    guest, cart, url = s["guest"], s["cart"], s["checkout"]
    cart.update(method=method, total="0.01")
    original_count = Contact.objects.count()
    with patch("saas.merchant_providers.mercado_request", side_effect=preference) as create:
        response = guest.post(url, cart, format="json")
        assert response.status_code == 201, response.content
        assert guest.post(url, cart, format="json").json() == response.json()
        assert guest.post(url, {**cart, "name": "Outro"}, format="json").status_code == 400
        assert create.call_count == 1
    purchase = CatalogPurchase.objects.get()
    assert purchase.amount == 130 and cart["phone"] not in purchase.buyer_encrypted
    assert not Sale.objects.exists() and Contact.objects.count() == original_count + 1
    assert purchase.contact is not None
    assert purchase.contact.name == cart["name"] and purchase.contact.phone == cart["phone"]
    status_url = reverse("catalog-purchase", args=[response.json()["token"]])
    assert guest.get(status_url + "?status=approved").json()["status"] == "ready"
    assert b"unit_cost" not in response.content and cart["name"].encode() not in response.content
    payment = {"collector_id": 123, "id": 777, "external_reference": str(purchase.pk), "status": "approved",
               "currency_id": "BRL", "transaction_amount": 130, "live_mode": True,
               "payment_type_id": "credit_card" if method == "credit_card" else "bank_transfer",
               "payment_method_id": "visa" if method == "credit_card" else "pix",
               "transaction_details": {"net_received_amount": 125}}
    assert notify(guest, {**payment, "transaction_amount": 1}).status_code == 503
    assert notify(guest, {**payment, "status": "pending"}).status_code == 200
    assert not Sale.objects.exists()
    assert s["admin"].delete(s["links"] + "?token=" + s["token"]).status_code == 204
    with patch("saas.merchant_checkout.send_whatsapp_text") as send:
        assert notify(guest, payment).status_code == notify(guest, payment).status_code == 200
        send.assert_not_called()
    sale = Sale.objects.get()
    assert sale.company == s["company"] and sale.contact.phone == cart["phone"]
    assert sale.attribution == "external" and not sale.order_id and not sale.conversation_id
    assert Conversation.objects.count() == 1 and Contact.objects.count() == original_count + 1
    assert sale.lines.count() == 2 and sale.lines.get(catalog_item=s["product"]).unit_cost == 8
    assert SalePayment.objects.get().amount == 130
    assert not CatalogPurchase.objects.get().buyer_encrypted
    assert guest.get(status_url).json()["provider_url"] == ""
    dashboard = reverse("api-finance-dashboard", args=[s["company"].pk])
    finance = s["admin"].get(dashboard).json()
    assert finance["confirmed_sales"] == 1 and finance["ai_assisted_sales"] == 0
    assert finance["received_after_known_fees"] == "125.00" and finance["by_gateway"][0]["label"] == "Mercado Pago"
    refund = {**payment, "status": "refunded"}
    assert notify(guest, refund).status_code == notify(guest, refund).status_code == 200
    assert guest.get(status_url).json()["status"] == "refunded"
    assert SalePayment.objects.filter(kind="refund").count() == 1
    assert s["admin"].get(dashboard).json()["received_net"] == "0.00"


def test_uncertain_checkout_is_not_recreated(shop):
    s = shop
    with patch("saas.merchant_providers.mercado_request", side_effect=MerchantProviderError("timeout")) as mp:
        assert s["guest"].post(s["checkout"], s["cart"], format="json").status_code == 400
        assert s["guest"].post(s["checkout"], s["cart"], format="json").status_code == 409
        assert mp.call_count == 1
    assert CatalogPurchase.objects.get().state == "review"


def test_single_service_checkout_and_independent_revocation(shop):
    s = shop
    token = s["admin"].post(s["links"], {"item_id": str(s["service"].pk)}, format="json").json()["token"]
    assert s["admin"].delete(s["links"] + "?token=" + s["token"]).status_code == 204
    s["cart"]["items"] = [s["cart"]["items"][1]]
    with patch("saas.public_catalog.create_mercado_preference", return_value=("ref", "https://www.mercadopago.com.br/")) as mp:
        response = s["guest"].post(reverse("catalog-checkout", args=[token]), s["cart"], format="json")
        assert response.status_code == 201
        assert response.json()["total"] == "100.00"
        assert mp.call_args.args[1][0]["title"] == "Oficina"
        assert not Sale.objects.exists()


def test_sandbox_return_uses_verified_payment_without_revenue(shop):
    s = shop
    s["cart"]["environment"] = "sandbox"
    del s["cart"]["name"], s["cart"]["phone"]
    assert s["guest"].post(s["checkout"], s["cart"], format="json").status_code == 400
    s["seller"].environment = "sandbox"
    s["seller"].save()
    with patch("saas.merchant_providers.mercado_request", side_effect=preference):
        response = s["guest"].post(s["checkout"], s["cart"], format="json")
        assert response.status_code == 201
    purchase = CatalogPurchase.objects.get()
    assert not purchase.buyer_encrypted
    payment = {"collector_id": 123, "id": 777, "external_reference": str(purchase.pk), "status": "approved",
               "currency_id": "BRL", "transaction_amount": 130, "live_mode": False, "payment_type_id": "credit_card"}
    url = reverse("catalog-purchase", args=[response.json()["token"]])
    with patch("saas.merchant_checkout.mercado_request", side_effect=[{"results": []}, {"results": [payment]}, payment]):
        assert s["guest"].post(url + "?status=approved").json()["status"] == "ready"
        assert s["guest"].post(url).json()["status"] == "paid"
    assert not Sale.objects.exists() and not SalePayment.objects.exists()
