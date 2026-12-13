"""Tenant-scoped payment setup and checkout endpoints."""

import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .api import _company_for_request
from .api_serializers import MediaAssetSerializer
from .merchant_checkout import (ensure_checkout, public_url, reconcile_asaas_checkout, reconcile_payment,
                                refresh_mercado_payment, send_order_checkout)
from .merchant_providers import (MerchantProviderError, asaas_request, mercado_oauth, mercado_request,
                                 seal, unseal)
from .models import CatalogItem, CatalogPurchase, MediaAsset, MerchantCheckout, MerchantPaymentConnection, MerchantWebhookEvent, Message, Order
from .events import queue_change


def _connection_in_use(connection):
    return (MerchantCheckout.objects.filter(connection=connection).exists()
            or CatalogPurchase.objects.filter(connection=connection).exists())


def connection_data(connection):
    return {"provider": connection.provider, "environment": connection.environment, "state": connection.state,
            "credential_hint": connection.credentials_hint, "account_id": connection.account_id,
            "account_name": connection.account_name, "validated_at": connection.validated_at,
            "is_default": connection.is_default, "send_payment_confirmation": connection.send_payment_confirmation,
            "payments_enabled": connection.environment != "production" or settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION,
            "webhook_ready": (bool(connection.webhook_id and connection.webhook_token_encrypted)
                              or connection.provider == "mercado_pago" and bool(settings.MERCADO_PAGO_WEBHOOK_SECRET))}


def _validate_mercado_environment(identity, environment):
    tags = identity.get("tags")
    test_tag = isinstance(tags, list) and "test_user" in tags
    test_email = str(identity.get("email") or "").lower().endswith("@testuser.com")
    if environment == "sandbox" and not (test_tag and test_email):
        raise MerchantProviderError("A credencial não foi identificada como conta de teste do Mercado Pago.", definitive=True)
    if environment == "production" and (test_tag or test_email):
        raise MerchantProviderError("Use credenciais de produção no ambiente de produção.", definitive=True)


class MerchantConnectionView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        connections = MerchantPaymentConnection.objects.filter(company=company)
        if not settings.MERCHANT_ASAAS_ENABLED:
            connections = connections.exclude(provider=MerchantPaymentConnection.Provider.ASAAS)
        return Response([connection_data(c) for c in connections.order_by("provider")])

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        action = request.data.get("action")
        provider = request.data.get("provider")
        if action == "branding":
            asset_id = request.data.get("checkout_logo_asset_id")
            if asset_id:
                asset = MediaAsset.objects.filter(pk=asset_id, company=company, file_type=MediaAsset.FileType.IMAGE,
                                                  status=MediaAsset.Status.READY, is_active=True).first()
                if asset is None:
                    raise ValidationError({"checkout_logo_asset_id": "Escolha uma imagem ativa da empresa."})
            else:
                asset = None
            company.checkout_logo_asset = asset
            company.save(update_fields=["checkout_logo_asset"])
            return Response({"checkout_logo_asset_id": str(asset.pk) if asset else None})
        if provider not in MerchantPaymentConnection.Provider.values:
            raise ValidationError({"provider": "Provedor inválido."})
        if provider == MerchantPaymentConnection.Provider.ASAAS and not settings.MERCHANT_ASAAS_ENABLED:
            raise ValidationError({"provider": "Integração comercial Asaas ainda indisponível."})
        if action == "connect" and provider == "asaas":
            key = str(request.data.get("api_key") or "").strip()
            environment = request.data.get("environment")
            if environment not in {"sandbox", "production"} or len(key) < 20 or len(key) > 300:
                raise ValidationError({"api_key": "Informe chave e ambiente válidos."})
            if environment == "production" and not settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION:
                raise ValidationError({"environment": "Conexões reais ainda não habilitadas."})
            temp = MerchantPaymentConnection(company=company, provider=provider, environment=environment,
                                             credentials_encrypted=seal({"api_key": key}))
            try:
                asaas_request(temp, "GET", "/myAccount/status/")
            except MerchantProviderError as exc:
                raise ValidationError({"detail": str(exc)}) from None
            with transaction.atomic():
                connection, _ = MerchantPaymentConnection.objects.select_for_update().get_or_create(company=company, provider=provider)
                if _connection_in_use(connection):
                    raise ValidationError({"detail": "Conta já usada em pedidos; contate o suporte para reconectar."})
                if connection.webhook_id:
                    raise ValidationError({"detail": "Desconecte a integração anterior antes de trocar a chave."})
                connection.environment = environment
                connection.credentials_encrypted = temp.credentials_encrypted
                connection.credentials_hint = "••••" + key[-4:]
                connection.state = MerchantPaymentConnection.State.REVIEW
                connection.validated_at = timezone.now()
                connection.save()
            # Provisioning is attempted only when a public HTTPS endpoint exists.
            if settings.GESTTECH_PUBLIC_URL.startswith("https://"):
                webhook_token = secrets.token_urlsafe(40)
                url = settings.GESTTECH_PUBLIC_URL.rstrip("/") + f"/api/webhooks/merchant/asaas/{connection.pk}/"
                try:
                    response = asaas_request(connection, "POST", "/webhooks", payload={
                        "name": "Gest Tech pedidos", "url": url, "enabled": True, "interrupted": False,
                        "apiVersion": 3, "authToken": webhook_token, "sendType": "SEQUENTIALLY",
                        "events": ["CHECKOUT_PAID", "CHECKOUT_CANCELED", "CHECKOUT_EXPIRED",
                                   "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED", "PAYMENT_REFUNDED", "PAYMENT_CHARGEBACK_REQUESTED"],
                    })
                    if not response.get("id"):
                        raise MerchantProviderError("Webhook Asaas sem ID.")
                    connection.webhook_token_encrypted = seal({"token": webhook_token})
                    connection.webhook_id = str(response["id"])[:100]
                    connection.state = MerchantPaymentConnection.State.CONNECTED
                    connection.save(update_fields=["webhook_token_encrypted", "webhook_id", "state", "updated_at"])
                except MerchantProviderError:
                    pass
            return Response(connection_data(connection))
        if action == "connect" and provider == "mercado_pago":
            token = str(request.data.get("access_token") or "").strip()
            webhook_secret = str(request.data.get("webhook_secret") or "").strip()
            environment = request.data.get("environment")
            if environment not in {"sandbox", "production"} or not 20 <= len(token) <= 300:
                raise ValidationError({"access_token": "Informe o Access Token e o ambiente corretos."})
            if not 20 <= len(webhook_secret) <= 300:
                raise ValidationError({"webhook_secret": "Informe a chave secreta das notificações Webhook."})
            if environment == "production" and not settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION:
                raise ValidationError({"environment": "Conexões reais ainda não habilitadas."})
            # A production token must not be confused with a test credential.
            if environment == "production" and token.startswith("TEST-"):
                raise ValidationError({"access_token": "Use o Access Token de produção desta aplicação."})
            temporary = MerchantPaymentConnection(
                company=company, provider=provider, environment=environment,
                credentials_encrypted=seal({"access_token": token}),
            )
            try:
                identity = mercado_request(temporary, "GET", "/users/me")
                _validate_mercado_environment(identity, environment)
            except MerchantProviderError as exc:
                raise ValidationError({"detail": str(exc)}) from None
            account_id = str(identity.get("id") or "")
            if not account_id.isdecimal() or len(account_id) > 100:
                raise ValidationError({"detail": "Não foi possível identificar a conta Mercado Pago."})
            with transaction.atomic():
                connection, _ = MerchantPaymentConnection.objects.select_for_update().get_or_create(company=company, provider=provider)
                if _connection_in_use(connection):
                    raise ValidationError({"detail": "Conta já usada em pedidos; contate o suporte para reconectar."})
                connection.environment = environment
                connection.credentials_encrypted = temporary.credentials_encrypted
                connection.credentials_hint = "••••" + token[-4:]
                connection.webhook_token_encrypted = seal({"token": webhook_secret})
                connection.webhook_id = "manual"
                connection.account_id = account_id
                connection.account_name = str(identity.get("nickname") or "")[:160]
                connection.token_expires_at = None
                connection.state = MerchantPaymentConnection.State.CONNECTED
                connection.validated_at = timezone.now()
                connection.save()
            return Response(connection_data(connection))
        connection = get_object_or_404(MerchantPaymentConnection, company=company, provider=provider)
        if action == "test":
            try:
                if provider == "asaas":
                    asaas_request(connection, "GET", "/myAccount/status/")
                else:
                    user = mercado_request(connection, "GET", "/users/me")
                    if str(user.get("id")) != connection.account_id:
                        raise MerchantProviderError("Conta Mercado Pago divergente.")
                    _validate_mercado_environment(user, connection.environment)
            except MerchantProviderError as exc:
                connection.state = MerchantPaymentConnection.State.REVIEW
                connection.save(update_fields=["state", "updated_at"])
                raise ValidationError({"detail": str(exc)}) from None
            connection.validated_at = timezone.now()
            if provider == "mercado_pago" or connection.webhook_id:
                connection.state = MerchantPaymentConnection.State.CONNECTED
            connection.save(update_fields=["validated_at", "state", "updated_at"])
        elif action == "default":
            if connection.state != MerchantPaymentConnection.State.CONNECTED:
                raise ValidationError({"detail": "Teste e conecte a conta antes de torná-la padrão."})
            with transaction.atomic():
                MerchantPaymentConnection.objects.filter(company=company).update(is_default=False)
                connection.is_default = True
                connection.save(update_fields=["is_default", "updated_at"])
        elif action == "confirmation":
            if request.data.get("enabled") not in {"true", "false"}:
                raise ValidationError({"enabled": "Escolha ativar ou desativar."})
            connection.send_payment_confirmation = request.data["enabled"] == "true"
            connection.save(update_fields=["send_payment_confirmation", "updated_at"])
        elif action == "disconnect":
            return self._disconnect(connection, provider)
        else:
            raise ValidationError({"action": "Ação inválida."})
        return Response(connection_data(connection))

    @transaction.atomic
    def _disconnect(self, connection, provider):
        connection = MerchantPaymentConnection.objects.select_for_update().get(pk=connection.pk)
        if _connection_in_use(connection):
            raise ValidationError({"detail": "Esta conta já tem cobranças registradas; contate o suporte para desconectar sem perder a conciliação."})
        if provider == "asaas" and connection.webhook_id:
            try:
                removed = asaas_request(connection, "DELETE", f"/webhooks/{connection.webhook_id}")
            except MerchantProviderError as exc:
                raise ValidationError({"detail": str(exc)}) from None
            if removed.get("deleted") is not True:
                raise ValidationError({"detail": "Não foi possível desativar o webhook Asaas."})
        connection.credentials_encrypted = ""
        connection.webhook_token_encrypted = ""
        connection.webhook_id = ""
        connection.credentials_hint = ""
        connection.state = MerchantPaymentConnection.State.DISCONNECTED
        connection.is_default = False
        connection.save(update_fields=["credentials_encrypted", "webhook_token_encrypted", "webhook_id", "credentials_hint", "state", "is_default", "updated_at"])
        return Response(connection_data(connection))


class MerchantBrandingView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        return Response({"checkout_logo_asset_id": str(company.checkout_logo_asset_id) if company.checkout_logo_asset_id else None})

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        upload = request.FILES.get("file")
        extensions = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
        if not upload or upload.content_type not in extensions or upload.size > 2 * 1024 * 1024:
            raise ValidationError({"file": "Envie uma imagem PNG, JPG ou WebP de até 2 MB."})
        upload.name = "logo." + extensions[upload.content_type]
        serializer = MediaAssetSerializer(data={
            "name": "Logotipo do checkout", "description": "Marca exibida no pedido público.",
            "file": upload, "allow_ai_send": False, "search_text": "Logotipo do checkout",
        }, context={"company": company})
        serializer.is_valid(raise_exception=True)
        # Use the same storage and content checks, without indexing or sending it to the AI.
        with transaction.atomic():
            logo = serializer.save()
            logo.status = MediaAsset.Status.READY
            logo.save(update_fields=["status"])
            company.checkout_logo_asset = logo
            company.save(update_fields=["checkout_logo_asset"])
        return Response({"checkout_logo_asset_id": str(logo.pk)}, status=201)


class MercadoOAuthStartView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id):
        _company_for_request(request, company_id, "admin")
        if not all((settings.MERCADO_PAGO_APP_ID, settings.MERCADO_PAGO_APP_SECRET, settings.MERCADO_PAGO_WEBHOOK_SECRET)):
            raise ValidationError({"detail": "Aplicação Mercado Pago ainda não configurada."})
        nonce = secrets.token_urlsafe(32)
        request.session["merchant_mp_oauth_nonce"] = nonce
        state = signing.dumps({"company_id": str(company_id), "user_id": request.user.pk, "nonce": nonce}, salt="merchant-mp-oauth")
        callback = request.build_absolute_uri(f"/api/v1/companies/{company_id}/payment-integrations/mercado-pago/callback/")
        url = "https://auth.mercadopago.com.br/authorization?" + urlencode({
            "client_id": settings.MERCADO_PAGO_APP_ID, "response_type": "code", "platform_id": "mp",
            "redirect_uri": callback, "state": state, "scope": "offline_access",
        })
        return Response({"url": url})


class MercadoOAuthCallbackView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        try:
            state = signing.loads(request.query_params.get("state", ""), salt="merchant-mp-oauth", max_age=600)
        except signing.BadSignature:
            raise ValidationError({"detail": "Autorização expirada ou inválida."}) from None
        if (state.get("company_id") != str(company_id) or state.get("user_id") != request.user.pk
                or not hmac.compare_digest(state.get("nonce", ""), request.session.get("merchant_mp_oauth_nonce", ""))):
            raise ValidationError({"detail": "Autorização não corresponde a esta sessão."})
        request.session.pop("merchant_mp_oauth_nonce", None)
        code = request.query_params.get("code", "")
        if not code or len(code) > 1000:
            raise ValidationError({"detail": "Código de autorização ausente."})
        callback = request.build_absolute_uri(f"/api/v1/companies/{company_id}/payment-integrations/mercado-pago/callback/")
        try:
            result = mercado_oauth({"grant_type": "authorization_code", "code": code, "redirect_uri": callback})
        except MerchantProviderError as exc:
            raise ValidationError({"detail": str(exc)}) from None
        if result.get("live_mode") and not settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION:
            raise ValidationError({"detail": "Conexões reais ainda não habilitadas."})
        with transaction.atomic():
            connection, _ = MerchantPaymentConnection.objects.select_for_update().get_or_create(company=company, provider="mercado_pago")
            if _connection_in_use(connection):
                raise ValidationError({"detail": "Conta já usada em pedidos; contate o suporte para reconectar."})
            connection.credentials_encrypted = seal({"access_token": result["access_token"], "refresh_token": result["refresh_token"]})
            connection.credentials_hint = "••••" + result["access_token"][-4:]
            connection.webhook_token_encrypted = ""
            connection.webhook_id = ""
            connection.account_id = str(result["user_id"])
            connection.environment = "production" if result.get("live_mode") else "sandbox"
            connection.token_expires_at = timezone.now() + timedelta(seconds=int(result["expires_in"]))
            connection.validated_at = timezone.now()
            connection.state = MerchantPaymentConnection.State.CONNECTED
            connection.save()
        return redirect(settings.GESTTECH_PUBLIC_URL.rstrip("/") + "/settings?payment=connected")


class MerchantOrderActionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, order_id, action):
        company, _ = _company_for_request(request, company_id, "admin")
        order = get_object_or_404(Order, company=company, pk=order_id)
        if action not in {"link", "send", "resend", "status", "cancel", "history"}:
            raise ValidationError({"action": "Ação inválida."})
        if action == "history":
            messages = Message.objects.filter(company=company, conversation=order.conversation,
                                              idempotency_key__startswith=f"merchant-order:{order.pk}").order_by("created_at")
            return Response({"messages": [{"id": message.pk, "status": message.status,
                                            "created_at": message.created_at, "sent_at": message.sent_at}
                                           for message in messages]})
        if action == "cancel":
            checkout = get_object_or_404(MerchantCheckout.objects.select_related("connection"), order=order)
            if checkout.state != MerchantCheckout.State.READY:
                raise ValidationError({"detail": "Só é possível cancelar checkout aguardando pagamento."})
            if checkout.connection.provider != "asaas":
                raise ValidationError({"detail": "Cancelamento automático deste provedor indisponível; contate o suporte."})
            try:
                result = asaas_request(checkout.connection, "POST", f"/checkouts/{checkout.provider_reference}/cancel")
            except MerchantProviderError as exc:
                raise ValidationError({"detail": str(exc)}) from None
            if result.get("status") != "CANCELED" or str(result.get("id")) != checkout.provider_reference:
                raise ValidationError({"detail": "Cancelamento não confirmado pelo Asaas."})
            MerchantCheckout.objects.filter(pk=checkout.pk, state=MerchantCheckout.State.READY).update(state=MerchantCheckout.State.CANCELLED)
            queue_change(company_id=company.pk, kind="order")
            checkout.state = MerchantCheckout.State.CANCELLED
            return Response({"checkout_url": public_url(checkout), "checkout_state": checkout.state,
                             "notice_status": order.customer_notice_status, "notice_error": ""})
        try:
            checkout = ensure_checkout(order) if action != "status" else get_object_or_404(MerchantCheckout, order=order)
        except MerchantProviderError as exc:
            raise ValidationError({"detail": str(exc)}) from None
        if action == "status" and checkout.state in {MerchantCheckout.State.READY, MerchantCheckout.State.PAID}:
            try:
                if checkout.connection.provider == "asaas" and checkout.provider_reference:
                    reconcile_asaas_checkout(checkout)
                elif checkout.connection.provider == "mercado_pago":
                    refresh_mercado_payment(checkout)
            except MerchantProviderError as exc:
                raise ValidationError({"detail": str(exc)}) from None
            checkout.refresh_from_db()
        if action in {"send", "resend"}:
            order = send_order_checkout(order, checkout, resend=action == "resend")
        return Response({"checkout_url": public_url(checkout), "checkout_state": checkout.state,
                         "notice_status": order.customer_notice_status, "notice_error": order.customer_notice_error})


class PublicMerchantCheckoutView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, token):
        checkout = get_object_or_404(MerchantCheckout.objects.select_related("order__company", "order__conversation__contact"), public_token=token)
        order = checkout.order
        checkout_state = checkout.state
        if checkout_state == MerchantCheckout.State.READY and (
            order.payment_expires_at and order.payment_expires_at <= timezone.now()
            or checkout.connection.provider == "asaas" and checkout.created_at + timedelta(hours=24) <= timezone.now()
        ):
            checkout_state = MerchantCheckout.State.EXPIRED
        public_items = []
        for item in order.items:
            public_item = {key: item.get(key) for key in ("name", "kind", "description", "unit", "quantity", "unit_price", "discount_amount", "surcharge_amount", "line_total")}
            catalog_item = CatalogItem.objects.filter(pk=item.get("catalog_item_id"), company=order.company).first()
            if catalog_item and catalog_item.media_assets.filter(file_type=MediaAsset.FileType.IMAGE, status=MediaAsset.Status.READY, is_active=True).exists():
                public_item["image_url"] = f"/api/v1/public/orders/{token}/items/{catalog_item.pk}/image/"
            public_items.append(public_item)
        logo = order.company.checkout_logo_asset
        logo_url = (f"/api/v1/public/orders/{token}/logo/" if logo and logo.company_id == order.company_id
                    and logo.file_type == MediaAsset.FileType.IMAGE and logo.status == MediaAsset.Status.READY and logo.is_active else "")
        return Response({"order_number": str(order.pk)[:8].upper(), "company_name": order.company.name,
                         "logo_url": logo_url,
                         "customer_name": order.conversation.contact.name[:80], "items": public_items,
                         "contact_whatsapp": order.conversation.whatsapp_number.display_phone_number if order.conversation.whatsapp_number else "",
                         "subtotal": order.subtotal, "discount_amount": order.discount_amount,
                         "surcharge_amount": order.surcharge_amount, "shipping_amount": order.shipping_amount,
                         "total": order.total, "payment_method": order.payment_method,
                         "installments": order.installments, "status": checkout_state,
                         "environment": checkout.connection.environment,
                         "provider_url": checkout.provider_url if checkout_state == MerchantCheckout.State.READY else ""})


class PublicMerchantItemImageView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, token, item_id):
        checkout = get_object_or_404(MerchantCheckout.objects.select_related("order"), public_token=token)
        if str(item_id) not in {str(row.get("catalog_item_id")) for row in checkout.order.items}:
            return HttpResponse(status=404)
        item = get_object_or_404(CatalogItem, pk=item_id, company_id=checkout.order.company_id)
        asset = item.media_assets.filter(company_id=checkout.order.company_id, file_type=MediaAsset.FileType.IMAGE,
                                         status=MediaAsset.Status.READY, is_active=True).first()
        if asset is None:
            return HttpResponse(status=404)
        response = FileResponse(asset.file.open("rb"), content_type=asset.mime_type)
        response["Cache-Control"] = "private, max-age=300"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class PublicMerchantLogoView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request, token):
        checkout = get_object_or_404(MerchantCheckout.objects.select_related("order__company__checkout_logo_asset"), public_token=token)
        asset = checkout.order.company.checkout_logo_asset
        if not asset or asset.company_id != checkout.order.company_id or asset.file_type != MediaAsset.FileType.IMAGE or asset.status != MediaAsset.Status.READY or not asset.is_active:
            return HttpResponse(status=404)
        response = FileResponse(asset.file.open("rb"), content_type=asset.mime_type)
        response["Cache-Control"] = "private, max-age=300"
        response["X-Content-Type-Options"] = "nosniff"
        return response


@csrf_exempt
def merchant_asaas_webhook(request, connection_id):
    if request.method != "POST" or len(request.body) > 200_000:
        return HttpResponse(status=405 if request.method != "POST" else 413)
    connection = MerchantPaymentConnection.objects.filter(pk=connection_id, provider="asaas", state="connected").first()
    if not connection or not connection.webhook_token_encrypted:
        return HttpResponse(status=404)
    expected = unseal(connection.webhook_token_encrypted).get("token", "")
    if not expected or not hmac.compare_digest(request.headers.get("asaas-access-token", ""), expected):
        return HttpResponse(status=403)
    try:
        payload = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)
    if not isinstance(payload, dict):
        return HttpResponse(status=400)
    event_id = str(payload.get("id") or "")
    event_type = payload.get("event")
    checkout_data = payload.get("checkout") if isinstance(payload.get("checkout"), dict) else {}
    payment_data = payload.get("payment") if isinstance(payload.get("payment"), dict) else {}
    if not event_id or len(event_id) > 160 or (not checkout_data and not payment_data):
        return HttpResponse(status=400)
    if MerchantWebhookEvent.objects.filter(connection=connection, event_id=event_id).exists():
        return HttpResponse(status=200)
    reference = str(checkout_data.get("id") or payment_data.get("checkoutSession") or "")
    checkout = MerchantCheckout.objects.filter(connection=connection, provider_reference=reference).first()
    if checkout and event_type in {"CHECKOUT_PAID", "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED", "PAYMENT_REFUNDED", "PAYMENT_CHARGEBACK_REQUESTED"}:
        try:
            confirmed = reconcile_asaas_checkout(checkout)
        except MerchantProviderError:
            return HttpResponse(status=503)
        if not confirmed:
            return HttpResponse(status=503)
    elif checkout and event_type in {"CHECKOUT_CANCELED", "CHECKOUT_EXPIRED"}:
        MerchantCheckout.objects.filter(pk=checkout.pk, state=MerchantCheckout.State.READY).update(
            state=MerchantCheckout.State.CANCELLED if event_type == "CHECKOUT_CANCELED" else MerchantCheckout.State.EXPIRED)
        queue_change(company_id=connection.company_id, kind="order")
    MerchantWebhookEvent.objects.get_or_create(connection=connection, event_id=event_id, defaults={"checkout": checkout})
    return HttpResponse(status=200)


def _valid_mp_signature(request, payment_id, secret):
    signature = request.headers.get("x-signature", "")
    request_id = request.headers.get("x-request-id", "")
    parts = dict(part.split("=", 1) for part in signature.split(",") if "=" in part)
    timestamp, digest = parts.get("ts", ""), parts.get("v1", "")
    if not re.fullmatch(r"[0-9]{10}|[0-9]{13}", timestamp) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not request_id:
        return False
    epoch_seconds = int(timestamp) / 1000 if len(timestamp) == 13 else int(timestamp)
    if abs(timezone.now().timestamp() - epoch_seconds) > 600:
        return False
    manifest = f"id:{payment_id};request-id:{request_id};ts:{timestamp};"
    expected = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, expected)


@csrf_exempt
def merchant_mercado_webhook(request):
    if request.method != "POST" or len(request.body) > 200_000:
        return HttpResponse(status=405 if request.method != "POST" else 413)
    try:
        payload = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return HttpResponse(status=400)
    payment_id = str((payload.get("data") or {}).get("id") or "")
    if request.GET.get("data.id") != payment_id:
        return HttpResponse(status=403)
    if not re.fullmatch(r"[0-9]{1,30}", payment_id):
        return HttpResponse(status=403)
    if payload.get("type") != "payment":
        return HttpResponse(status=200)
    # The signed event is a hint. Identify seller by a verified provider read, never by payload tenant data.
    verified_seller = False
    for connection in MerchantPaymentConnection.objects.filter(provider="mercado_pago", state="connected", account_id=str(payload.get("user_id") or "")):
        try:
            secret = (unseal(connection.webhook_token_encrypted).get("token", "")
                      if connection.webhook_token_encrypted else settings.MERCADO_PAGO_WEBHOOK_SECRET)
        except MerchantProviderError:
            continue
        if not secret or not _valid_mp_signature(request, payment_id, secret):
            continue
        try:
            payment = mercado_request(connection, "GET", f"/v1/payments/{payment_id}")
        except MerchantProviderError:
            return HttpResponse(status=503)
        if str(payment.get("collector_id")) != connection.account_id:
            continue
        verified_seller = True
        try:
            checkout_id = uuid.UUID(str(payment.get("external_reference")))
        except (ValueError, TypeError, AttributeError):
            # This seller may also receive payments outside the CRM.
            return HttpResponse(status=200)
        checkout = MerchantCheckout.objects.filter(connection=connection, pk=checkout_id).first()
        if checkout is None:
            checkout = CatalogPurchase.objects.filter(connection=connection, pk=checkout_id).first()
        if checkout is None:
            # The same seller can connect separate companies. Verify each connection
            # instead of acknowledging before finding the checkout's actual tenant.
            continue
        try:
            reconcile_payment(checkout, payment_id)
        except MerchantProviderError:
            return HttpResponse(status=503)
        MerchantWebhookEvent.objects.get_or_create(connection=connection, event_id=str(payload.get("id") or payment_id)[:160], defaults={"checkout": checkout if isinstance(checkout, MerchantCheckout) else None})
        return HttpResponse(status=200)
    return HttpResponse(status=200 if verified_seller else 403)
