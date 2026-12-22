"""Explicit public catalog links, guest checkout and private payment status."""
import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework import serializers
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .api import _company_for_request
from .billing import company_billing_available
from .merchant_checkout import refresh_mercado_payment
from .merchant_providers import MerchantProviderError, create_mercado_preference, seal
from .models import CatalogItem, CatalogLink, CatalogPurchase, MediaAsset, MerchantCheckout, MerchantPaymentConnection
from .scheduling import upsert_booking_contact


def _eligible(company):
    return CatalogItem.objects.filter(company=company, is_active=True, business_unit__company=company,
                                      business_unit__is_active=True).select_related("business_unit", "category")


def _link_data(link):
    return {"token": link.pk, "item_id": link.item_id}


class CatalogLinkView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        return Response([_link_data(link) for link in CatalogLink.objects.filter(company=company)])

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        if not isinstance(request.data, dict) or set(request.data) != {"item_id"}:
            raise ValidationError({"detail": "Informe o item ou selecione o catálogo completo."})
        item = None
        if request.data["item_id"] is not None:
            item_id = serializers.UUIDField().run_validation(request.data["item_id"])
            item = get_object_or_404(_eligible(company), pk=item_id)
        link, _ = CatalogLink.objects.get_or_create(company=company, item=item)
        return Response(_link_data(link))

    def delete(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        token = serializers.UUIDField().run_validation(request.query_params.get("token"))
        get_object_or_404(CatalogLink, pk=token, company=company).delete()
        return Response(status=204)


def _scope(token, *, lock=False):
    links = CatalogLink.objects.select_related("company")
    if lock:
        links = links.select_for_update(of=("self",))
    link = get_object_or_404(links, pk=token)
    if not company_billing_available(link.company):
        raise NotFound()
    items = _eligible(link.company)
    if link.item_id:
        items = items.filter(pk=link.item_id)
        if not items.exists():
            raise NotFound()
    return link, items


def _images(company):
    return MediaAsset.objects.filter(company=company, file_type="image", status="ready", is_active=True,
                                     mime_type__in=["image/png", "image/jpeg", "image/webp", "image/gif"])


def _image(item):
    return next((a for a in item.public_images if a.business_unit_id == item.business_unit_id), None)


def _variants(item):
    if not isinstance(item.variants, list):
        return []
    return list(dict.fromkeys(v for v in item.variants if isinstance(v, str) and 0 < len(v) <= 120 and v.strip()))


def _price(item):
    return item.promotional_price if item.promotional_price is not None else item.sale_price


def _buyable(item):
    return (item.price_mode == "fixed" and _price(item) is not None and _price(item) > 0
            and (not item.variants or bool(_variants(item))))


def _category(item):
    if item.category and item.category.company_id == item.company_id and item.category.is_active:
        return item.category.name
    return ""


def _seller(company, *, lock=False):
    query = MerchantPaymentConnection.objects.filter(company=company, provider="mercado_pago", state="connected")
    if lock:
        query = query.select_for_update()
    seller = query.first()
    if not seller or not seller.credentials_encrypted or not seller.account_id:
        return None
    if not seller.webhook_token_encrypted and not settings.MERCADO_PAGO_WEBHOOK_SECRET:
        return None
    if seller.environment == "sandbox" or (seller.environment == "production" and settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION):
        return seller
    return None


class GuestView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response


class PublicCatalogView(GuestView):
    def get(self, request, token):
        link, items = _scope(token)
        images = _images(link.company)
        items = items.prefetch_related(Prefetch("media_assets", queryset=images.order_by("created_at", "pk"),
                                                 to_attr="public_images")).order_by("name", "pk")
        seller = _seller(link.company)
        base = f"/api/v1/public/catalogs/{token}/"
        logo = link.company.checkout_logo_asset_id
        return Response({
            "company_name": link.company.name, "single": bool(link.item_id),
            "logo_url": base + "logo/" if logo and images.filter(pk=logo).exists() else "",
            "environment": seller.environment if seller else None,
            "items": [{
                "id": item.pk, "name": item.name, "description": item.description, "kind": item.kind,
                "category": _category(item), "unit": item.unit, "unit_id": item.business_unit_id,
                "unit_name": item.business_unit.trade_name or item.business_unit.name,
                "price_mode": item.price_mode,
                "price": str(_price(item)) if item.price_mode != "quote" and _price(item) is not None else None,
                "variants": _variants(item), "buyable": _buyable(item),
                "image_url": base + f"items/{item.pk}/image/" if _image(item) else "",
            } for item in items],
        })


class PublicCatalogImageView(GuestView):
    def get(self, request, token, item_id=None):
        link, items = _scope(token)
        images = _images(link.company)
        if item_id:
            item = get_object_or_404(items, pk=item_id)
            asset = images.filter(catalog_items=item, business_unit=item.business_unit).order_by("created_at", "pk").first()
        else:
            asset = images.filter(pk=link.company.checkout_logo_asset_id).first()
        if not asset or not asset.file:
            raise NotFound()
        try:
            response = FileResponse(asset.file.open("rb"), content_type=asset.mime_type)
        except FileNotFoundError:
            raise NotFound() from None
        response["X-Content-Type-Options"] = "nosniff"
        return response


class CartLine(serializers.Serializer):
    id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=99)
    expected_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    variant = serializers.CharField(required=False, allow_blank=True, default="", max_length=120, trim_whitespace=False)


class Cart(serializers.Serializer):
    request_id = serializers.UUIDField()
    items = CartLine(many=True, allow_empty=False, max_length=30)
    method = serializers.ChoiceField(choices=("pix", "credit_card"))
    environment = serializers.ChoiceField(choices=("production", "sandbox"))
    name = serializers.RegexField(r"^[^\r\n\x00]{2,120}$", max_length=120, required=False)
    phone = serializers.RegexField(r"^[0-9]{10,15}$", required=False, error_messages={"invalid": "Informe o telefone com DDD."})

    def validate(self, data):
        if data["environment"] == "production" and not (data.get("name") and data.get("phone")):
            raise ValidationError({"detail": "Informe seu nome e telefone com DDD."})
        return data


def _snapshot(items, cart):
    rows = items.select_for_update(of=("self",)).filter(pk__in=[row["id"] for row in cart]).order_by("pk")
    selected = {item.pk: item for item in rows}
    seen, lines = set(), []
    total = Decimal("0.00")
    if len({item.business_unit_id for item in selected.values()}) > 1:
        raise ValidationError({"detail": "Escolha itens de uma unidade por compra."})
    for row in cart:
        item = selected.get(row["id"])
        if not item or not _buyable(item):
            raise ValidationError({"detail": "Um dos itens não está disponível para compra."})
        price, variant, qty = _price(item), row["variant"], row["quantity"]
        if row["expected_price"] != price:
            raise ValidationError({"detail": "O preço mudou. Atualize o catálogo e confira o novo valor."})
        if variant not in (_variants(item) or [""]) or (item.pk, variant) in seen:
            raise ValidationError({"detail": "Escolha uma variação válida e ajuste a quantidade na mesma linha."})
        seen.add((item.pk, variant))
        name = item.name if not variant else f"{item.name[:195 - len(variant)]} · {variant}"
        lines.append({"catalog_item_id": str(item.pk), "name": name, "kind": item.kind, "unit": item.unit,
                      "quantity": qty, "unit_price": str(price), "line_total": str(price * qty),
                      "unit_cost": str(item.unit_cost) if item.unit_cost is not None else None,
                      "category_name": _category(item)})
        total += price * qty
    if total > Decimal("9999999999.99"):
        raise ValidationError({"detail": "O total da compra excede o limite."})
    return lines, total, next(iter(selected.values())).business_unit


def _digest(value):
    return salted_hmac("public-catalog", json.dumps(value, sort_keys=True, default=str), algorithm="sha256").hexdigest()


def _reserve(token, data):
    key = _digest([token, data["request_id"]])
    fingerprint = _digest(data)
    with transaction.atomic():
        link, items = _scope(token, lock=True)
        purchase = CatalogPurchase.objects.filter(request_key=key).first()
        if purchase:
            if purchase.payload_hash != fingerprint:
                raise ValidationError({"detail": "Esta tentativa já foi usada em outra compra."})
            return purchase, False
        seller = _seller(link.company, lock=True)
        if not seller or seller.environment != data["environment"]:
            raise ValidationError({"detail": "O pagamento online mudou ou está indisponível. Atualize o catálogo."})
        lines, total, unit = _snapshot(items, data["items"])
        contact = None
        if data.get("name") and data.get("phone"):
            contact = upsert_booking_contact(
                link.company, name=data["name"], phone=data["phone"],
            )
        purchase = CatalogPurchase.objects.create(
            business_unit=unit, connection=seller, contact=contact,
            payment_method=data["method"], items=lines,
            amount=total, request_key=key, payload_hash=fingerprint, expires_at=timezone.now() + timedelta(hours=24),
            buyer_encrypted=seal({"name": data["name"], "phone": data["phone"]}) if seller.environment == "production" else "",
        )
    return purchase, True


class PurchaseThrottle(AnonRateThrottle):
    scope = "catalog_purchase"
    rate = "15/min"


class PublicCatalogCheckoutView(GuestView):
    throttle_classes = (PurchaseThrottle,)

    def post(self, request, token):
        cart = Cart(data=request.data)
        cart.is_valid(raise_exception=True)
        try:
            purchase, created = _reserve(token, cart.validated_data)
        except MerchantProviderError:
            raise ValidationError({"detail": "O pagamento online está indisponível."}) from None
        if created:
            items = [{"id": line["catalog_item_id"], "title": line["name"], "currency_id": "BRL",
                      "quantity": line["quantity"], "unit_price": float(line["unit_price"])} for line in purchase.items]
            try:
                reference, url = create_mercado_preference(purchase, items, purchase.payment_method, 1,
                                                          purchase.expires_at, "compra")
            except MerchantProviderError:
                CatalogPurchase.objects.filter(pk=purchase.pk, state="creating").update(state="review")
                raise ValidationError({"detail": "Não foi possível confirmar a criação do checkout. Consulte a loja."}) from None
            CatalogPurchase.objects.filter(pk=purchase.pk, state="creating").update(
                provider_reference=reference, provider_url=url, state=MerchantCheckout.State.READY, updated_at=timezone.now(),
            )
            purchase.refresh_from_db()
        if purchase.state in {"creating", "review"}:
            return Response({"detail": "A loja está verificando este checkout. Não refaça o pagamento."}, status=409)
        return Response(_result(purchase), status=201 if created else 200)


def _result(purchase):
    state = purchase.state
    if state == "ready" and purchase.expires_at <= timezone.now():
        state = "expired"
    return {
        "token": purchase.public_token, "company_name": purchase.connection.company.name,
        "environment": purchase.connection.environment, "status": state, "total": str(purchase.amount),
        "items": [{key: row[key] for key in ("name", "quantity", "line_total")} for row in purchase.items],
        "provider_url": purchase.provider_url if state == "ready" else "",
    }


class PublicPurchaseView(GuestView):
    throttle_classes = (PurchaseThrottle,)

    def get(self, request, token):
        purchase = get_object_or_404(CatalogPurchase.objects.select_related("connection__company"), public_token=token)
        return Response(_result(purchase))

    def post(self, request, token):
        purchase = get_object_or_404(CatalogPurchase.objects.select_related("connection__company"), public_token=token)
        if purchase.state == MerchantCheckout.State.READY:
            try:
                refresh_mercado_payment(purchase)
            except MerchantProviderError:
                return Response({"detail": "Confirmação pendente. Confira novamente antes de tentar outro pagamento."}, status=503)
            purchase.refresh_from_db()
        return Response(_result(purchase))
