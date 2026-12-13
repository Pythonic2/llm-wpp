"""Merchant-owned payment API access. Never reuse Gest Tech subscription credentials."""

import json
import re
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.utils import timezone

from .models import MerchantPaymentConnection


class MerchantProviderError(Exception):
    def __init__(self, message="Integração de pagamento indisponível.", *, definitive=False):
        super().__init__(message)
        self.definitive = definitive


def cipher():
    key = settings.MERCHANT_CREDENTIAL_ENCRYPTION_KEY
    if not key:
        raise MerchantProviderError("Criptografia das integrações financeiras não configurada.")
    try:
        return Fernet(key.encode())
    except ValueError:
        raise MerchantProviderError("Chave de criptografia financeira inválida.") from None


def seal(value):
    return cipher().encrypt(json.dumps(value, separators=(",", ":")).encode()).decode()


def unseal(value):
    try:
        data = json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError):
        raise MerchantProviderError("Credencial financeira indisponível; reconecte a conta.") from None
    if not isinstance(data, dict):
        raise MerchantProviderError("Credencial financeira inválida.")
    return data


def asaas_base(connection):
    if connection.environment == "sandbox":
        return "https://api-sandbox.asaas.com/v3"
    if connection.environment == "production" and (settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION
                                                    or settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION):
        return "https://api.asaas.com/v3"
    raise MerchantProviderError("Cobranças reais ainda não habilitadas neste ambiente.")


def asaas_request(connection, method, path, *, payload=None, params=None):
    if (connection.environment == "production" and not settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION
            and (not settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION
                 or (method.upper(), path) not in {("GET", "/myAccount/status/"), ("GET", "/myAccount/status"),
                                                   ("POST", "/webhooks")}
                 and not (method.upper() == "DELETE" and re.fullmatch(r"/webhooks/[A-Za-z0-9_-]+", path)))):
        raise MerchantProviderError("Cobranças reais ainda não habilitadas neste ambiente.")
    if not re.fullmatch(r"/(?:myAccount/(?:status|commercialInfo)/?|checkouts(?:/[A-Za-z0-9_-]+/cancel)?|payments(?:/[A-Za-z0-9_-]+)?|webhooks(?:/[A-Za-z0-9_-]+)?)", path):
        raise MerchantProviderError("Operação Asaas não permitida.")
    token = unseal(connection.credentials_encrypted).get("api_key")
    if not token:
        raise MerchantProviderError("Chave Asaas ausente.")
    try:
        response = httpx.request(method, asaas_base(connection) + path, json=payload, params=params, timeout=12,
                                 headers={"access_token": token, "User-Agent": "GestTechCRM/1.0", "Accept": "application/json"})
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("response")
        return data
    except httpx.HTTPStatusError as exc:
        raise MerchantProviderError("Asaas recusou a operação.", definitive=exc.response.status_code in {400, 401, 403, 404, 422}) from None
    except (httpx.HTTPError, ValueError):
        raise MerchantProviderError("Não foi possível confirmar a operação no Asaas.") from None


def mercado_token(connection):
    credentials = unseal(connection.credentials_encrypted)
    if connection.token_expires_at and connection.token_expires_at <= timezone.now() + timedelta(minutes=5):
        if not settings.MERCADO_PAGO_APP_ID or not settings.MERCADO_PAGO_APP_SECRET or not credentials.get("refresh_token"):
            raise MerchantProviderError("Renove a autorização Mercado Pago.")
        refreshed = mercado_oauth({"grant_type": "refresh_token", "refresh_token": credentials["refresh_token"]})
        if str(refreshed["user_id"]) != connection.account_id:
            MerchantPaymentConnection.objects.filter(pk=connection.pk).update(state=MerchantPaymentConnection.State.REVIEW)
            raise MerchantProviderError("Conta Mercado Pago alterada durante renovação; reconecte a conta.")
        connection.credentials_encrypted = seal({"access_token": refreshed["access_token"], "refresh_token": refreshed["refresh_token"]})
        connection.token_expires_at = timezone.now() + timedelta(seconds=int(refreshed["expires_in"]))
        connection.account_id = str(refreshed["user_id"])
        connection.save(update_fields=["credentials_encrypted", "token_expires_at", "account_id", "updated_at"])
        credentials = unseal(connection.credentials_encrypted)
    token = credentials.get("access_token")
    if not token:
        raise MerchantProviderError("Autorização Mercado Pago ausente.")
    return token


def mercado_oauth(data):
    try:
        response = httpx.post("https://api.mercadopago.com/oauth/token", json={
            "client_id": settings.MERCADO_PAGO_APP_ID, "client_secret": settings.MERCADO_PAGO_APP_SECRET, **data,
        }, timeout=12)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not all(payload.get(key) for key in ("access_token", "refresh_token", "user_id", "expires_in")):
            raise ValueError("oauth")
        return payload
    except (httpx.HTTPError, ValueError):
        raise MerchantProviderError("Autorização Mercado Pago não confirmada.") from None


def mercado_request(connection, method, path, *, payload=None, params=None):
    if (connection.environment == "production" and not settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION
            and (not settings.MERCHANT_CONNECTIONS_ALLOW_PRODUCTION or (method.upper(), path) != ("GET", "/users/me"))):
        raise MerchantProviderError("Cobranças reais ainda não habilitadas neste ambiente.")
    if path == "/v1/payments/search":
        if method != "GET" or not params or not params.get("external_reference"):
            raise MerchantProviderError("Consulta de pagamento sem referência.")
    elif not re.fullmatch(r"/(?:users/me|checkout/preferences(?:/[A-Za-z0-9_-]+)?|v1/payments/[0-9]+)", path):
        raise MerchantProviderError("Operação Mercado Pago não permitida.")
    try:
        response = httpx.request(method, "https://api.mercadopago.com" + path, json=payload, params=params, timeout=12,
                                 headers={"Authorization": "Bearer " + mercado_token(connection), "Accept": "application/json"})
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("response")
        return data
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            MerchantPaymentConnection.objects.filter(pk=connection.pk).update(state=MerchantPaymentConnection.State.REVIEW)
        raise MerchantProviderError("Mercado Pago recusou a operação.", definitive=exc.response.status_code in {400, 401, 403, 404, 422}) from None
    except (httpx.HTTPError, ValueError):
        raise MerchantProviderError("Não foi possível confirmar a operação no Mercado Pago.") from None


def _amount(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("-1")


def provider_url(value, provider, environment):
    parsed = urlsplit(str(value or ""))
    hosts = ({"www.asaas.com", "asaas.com", "sandbox.asaas.com"} if provider == "asaas"
             else {"www.mercadopago.com.br", "mercadopago.com.br", "www.mercadopago.com", "mercadopago.com", "sandbox.mercadopago.com.br", "sandbox.mercadopago.com"})
    if parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username or parsed.password or parsed.port not in {None, 443}:
        raise MerchantProviderError("Link do provedor inválido.")
    if environment == "sandbox" and provider == "asaas" and parsed.hostname != "sandbox.asaas.com":
        raise MerchantProviderError("Link Asaas do ambiente errado.")
    return str(value)


def create_checkout(checkout):
    order, connection = checkout.order, checkout.connection
    if connection.state != MerchantPaymentConnection.State.CONNECTED or connection.company_id != order.company_id:
        raise MerchantProviderError("Conta financeira não conectada a esta empresa.")
    if connection.provider == MerchantPaymentConnection.Provider.ASAAS:
        minutes = 1440
        if order.payment_expires_at:
            minutes = int((order.payment_expires_at - timezone.now()).total_seconds() // 60)
            if not 10 <= minutes <= 1440:
                raise MerchantProviderError("Asaas aceita validade de 10 minutos a 24 horas.", definitive=True)
        # Allocate the approved global discount to hosted checkout lines in cents.
        remaining = order.discount_amount
        items = []
        for row in order.items:
            base = _amount(row["line_total"])
            deduction = min(base, remaining)
            remaining -= deduction
            value = base - deduction
            if value > 0:
                items.append({"name": f"{row['quantity']} × {row['name']}"[:200],
                              "description": row.get("description", "")[:1000], "quantity": 1, "value": float(value)})
        extra = order.shipping_amount + order.surcharge_amount
        if extra:
            items.append({"name": "Frete e acréscimos", "quantity": 1, "value": float(extra)})
        if remaining or not items or sum(Decimal(str(item["value"])) for item in items) != order.total:
            raise MerchantProviderError("Itens e total do checkout Asaas divergentes.", definitive=True)
        callback = f"{settings.GESTTECH_PUBLIC_URL.rstrip('/')}/order/{checkout.public_token}"
        payload = {"billingTypes": ["PIX" if order.payment_method == "pix" else "CREDIT_CARD"],
                   "chargeTypes": ["DETACHED"], "minutesToExpire": minutes,
                   "externalReference": str(checkout.pk),
                   "callback": {"successUrl": callback, "cancelUrl": callback, "expiredUrl": callback},
                   "items": items}
        if order.payment_method == "credit_card" and order.installments > 1:
            payload["chargeTypes"].append("INSTALLMENT")
            payload["installment"] = {"maxInstallmentCount": order.installments}
        response = asaas_request(connection, "POST", "/checkouts", payload=payload)
        try:
            reference = str(uuid.UUID(str(response.get("id"))))
        except (TypeError, ValueError):
            raise MerchantProviderError("Checkout Asaas sem identificador válido.") from None
        host = "sandbox.asaas.com" if connection.environment == "sandbox" else "asaas.com"
        url = f"https://{host}/checkoutSession/show?id={reference}"
    else:
        remaining = order.discount_amount
        items = []
        for row in order.items:
            base = _amount(row["line_total"])
            deduction = min(base, remaining)
            remaining -= deduction
            value = base - deduction
            if value > 0:
                items.append({"id": row["catalog_item_id"], "title": f"{row['quantity']} × {row['name']}",
                              "quantity": 1, "currency_id": "BRL", "unit_price": float(value)})
        extra = order.shipping_amount + order.surcharge_amount
        if extra:
            items.append({"title": "Frete e acréscimos", "quantity": 1, "currency_id": "BRL", "unit_price": float(extra)})
        if remaining or not items or sum(Decimal(str(item["unit_price"])) for item in items) != order.total:
            raise MerchantProviderError("Itens e total do checkout Mercado Pago divergentes.", definitive=True)
        return create_mercado_preference(checkout, items, order.payment_method, order.installments,
                                          order.payment_expires_at, "order")
    return reference, provider_url(url, connection.provider, connection.environment)


def create_mercado_preference(checkout, items, method, installments, expires_at, return_route):
    connection = checkout.connection
    if connection.provider != "mercado_pago" or connection.state != "connected":
        raise MerchantProviderError("Conta Mercado Pago indisponível.")
    excluded = ([{"id": "credit_card"}, {"id": "debit_card"}, {"id": "ticket"}] if method == "pix"
                else [{"id": "bank_transfer"}, {"id": "debit_card"}, {"id": "ticket"}])
    callback = f"{settings.GESTTECH_PUBLIC_URL.rstrip('/')}/{return_route}/{checkout.public_token}"
    payload = {"items": items, "external_reference": str(checkout.pk),
               "payment_methods": {"excluded_payment_types": excluded, "installments": installments},
               "back_urls": {"success": callback, "pending": callback, "failure": callback},
               "auto_return": "approved",
               "notification_url": settings.GESTTECH_PUBLIC_URL.rstrip("/") + "/api/webhooks/merchant/mercado-pago/"}
    if expires_at:
        payload.update({"expires": True, "expiration_date_from": timezone.now().isoformat(),
                        "expiration_date_to": expires_at.isoformat()})
    response = mercado_request(connection, "POST", "/checkout/preferences", payload=payload)
    reference = str(response.get("id") or "")
    # Mercado Pago uses init_point for test seller accounts as well.
    url = response.get("init_point")
    if not reference or not url or response.get("external_reference") != str(checkout.pk):
        raise MerchantProviderError("Preferência Mercado Pago divergente.")
    return reference, provider_url(url, connection.provider, connection.environment)
