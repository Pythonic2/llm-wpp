"""Mercado Pago subscriptions. A browser redirect or webhook body never grants access."""

import calendar
import hashlib
import hmac
import re
import uuid
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import BillingCheckout, BillingEvent, Company

COMPANY_KINDS = {BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY}


class MercadoPagoError(Exception):
    def __init__(self, message="Não foi possível confirmar a operação no Mercado Pago.", *, definitive=False):
        super().__init__(message)
        self.definitive = definitive


def mode():
    if settings.MERCADO_PAGO_MODE not in {"test", "production"}:
        raise MercadoPagoError("Ambiente Mercado Pago inválido.")
    if settings.MERCADO_PAGO_MODE == "production" and not settings.MERCADO_PAGO_ALLOW_PRODUCTION:
        raise MercadoPagoError("Mercado Pago de produção não autorizado.")
    return "production" if settings.MERCADO_PAGO_MODE == "production" else "sandbox"


class MercadoPagoClient:
    def __init__(self):
        self.token = settings.MERCADO_PAGO_ACCESS_TOKEN
        if not self.token or not settings.MERCADO_PAGO_WEBHOOK_SECRET:
            raise MercadoPagoError("Integração Mercado Pago não configurada.")
        mode()

    def request(self, method, path, *, json=None, params=None):
        if not path.startswith(("/preapproval", "/authorized_payments/", "/v1/payments/")):
            raise MercadoPagoError("Operação Mercado Pago inválida.")
        try:
            response = httpx.request(
                method, f"https://api.mercadopago.com{path}", json=json, params=params,
                timeout=12, headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("response")
            return data
        except httpx.HTTPStatusError as exc:
            raise MercadoPagoError(definitive=exc.response.status_code in {400, 401, 403, 404, 422}) from None
        except (httpx.HTTPError, ValueError):
            raise MercadoPagoError() from None


def _safe_checkout_url(value):
    parsed = urlparse(str(value))
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in {"mercadopago.com", "www.mercadopago.com", "mercadopago.com.br", "www.mercadopago.com.br"}:
        raise MercadoPagoError("Link de pagamento Mercado Pago inválido.")
    return str(value)


def _amount(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("-1")


def _back_url(checkout):
    base = settings.GESTTECH_PUBLIC_URL.rstrip("/")
    if not base.startswith("https://"):
        raise MercadoPagoError("URL pública HTTPS não configurada.")
    return f"{base}/checkout/status?token={checkout.status_token}"


def provision(checkout):
    """Create one pending preapproval; an ambiguous POST is held for manual reconciliation."""
    from .billing import BillingProviderError

    if mode() == "sandbox" and not settings.DEBUG and not settings.MERCADO_PAGO_ALLOW_PUBLIC_TEST:
        raise BillingProviderError("Cobrança de teste indisponível neste ambiente público.")

    with transaction.atomic():
        checkout = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
        if checkout.payment_environment != mode() or checkout.provider != BillingCheckout.Provider.MERCADO_PAGO:
            raise BillingProviderError("Ambiente de pagamento divergente.")
        if checkout.mercado_pago_subscription_id:
            return checkout
        if checkout.checkout_started_at:
            raise BillingProviderError("Compra em conciliação. Contate o suporte.")
        checkout.checkout_started_at = timezone.now()
        checkout.save(update_fields=["checkout_started_at", "updated_at"])
    attempted = False
    try:
        client = MercadoPagoClient()
        label = {
            BillingCheckout.Kind.FIRST_COMPANY: "Gest Tech - primeira empresa",
            BillingCheckout.Kind.EXTRA_COMPANY: "Gest Tech - empresa adicional",
            BillingCheckout.Kind.EXTRA_UNIT: "Gest Tech - unidade adicional",
            BillingCheckout.Kind.EXTRA_NUMBER: "Gest Tech - numero adicional",
        }[checkout.kind]
        back_url = _back_url(checkout)
        attempted = True
        result = client.request("POST", "/preapproval", json={
            "reason": label, "external_reference": str(checkout.pk),
            "payer_email": checkout.user.email,
            "auto_recurring": {"frequency": 1, "frequency_type": "months", "transaction_amount": float(checkout.amount), "currency_id": "BRL"},
            "back_url": back_url, "status": "pending",
        })
        subscription_id = str(result.get("id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", subscription_id):
            raise MercadoPagoError("Assinatura Mercado Pago não confirmada.")
        link = _safe_checkout_url(result.get("init_point"))
    except MercadoPagoError as exc:
        if not attempted or exc.definitive:
            BillingCheckout.objects.filter(pk=checkout.pk, status=BillingCheckout.Status.PENDING).update(checkout_started_at=None)
        else:
            BillingCheckout.objects.filter(pk=checkout.pk, status=BillingCheckout.Status.PENDING).update(status=BillingCheckout.Status.REVIEW)
        raise BillingProviderError(str(exc), definitive=exc.definitive) from None
    checkout.mercado_pago_subscription_id = subscription_id
    checkout.checkout_url = link
    checkout.save(update_fields=["mercado_pago_subscription_id", "checkout_url", "updated_at"])
    return checkout


def _month_after(day):
    year = day.year + (day.month == 12)
    month = 1 if day.month == 12 else day.month + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def _approved_payment(client, subscription_id, checkout):
    invoices = client.request("GET", "/authorized_payments/search", params={"preapproval_id": subscription_id, "limit": 100})
    rows = invoices.get("results")
    paging = invoices.get("paging") or {}
    if not isinstance(rows, list) or not isinstance(paging, dict):
        raise MercadoPagoError("Histórico de cobranças inválido.")
    try:
        total = int(paging.get("total", len(rows)))
    except (TypeError, ValueError):
        raise MercadoPagoError("Histórico de cobranças inválido.") from None
    if total > len(rows):
        raise MercadoPagoError("Histórico de cobranças incompleto.")
    approved = []
    for row in rows:
        if not isinstance(row, dict) or row.get("preapproval_id") != subscription_id:
            continue
        if row.get("currency_id") not in (None, "BRL"):
            continue
        if "transaction_amount" in row and _amount(row["transaction_amount"]) != checkout.amount:
            continue
        invoice_payment = row.get("payment") or {}
        if not isinstance(invoice_payment, dict) or invoice_payment.get("status") not in (None, "approved"):
            continue
        payment_id = invoice_payment.get("id") or row.get("payment_id")
        if not payment_id or not str(payment_id).isdigit():
            continue
        payment = client.request("GET", f"/v1/payments/{payment_id}")
        if payment.get("status") != "approved" or _amount(payment.get("transaction_amount")) != checkout.amount:
            continue
        if str(payment.get("id")) != str(payment_id):
            continue
        try:
            paid_at = datetime.fromisoformat(str(payment["date_approved"]).replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError):
            continue
        if timezone.is_naive(paid_at):
            continue
        approved.append((paid_at, str(payment_id)))
    return max(approved, default=None)


def reconcile(subscription_id, *, event_id=None, event_type="subscription_preapproval"):
    """Verify the subscription and an approved payment directly with Mercado Pago."""
    client = MercadoPagoClient()
    subscription = client.request("GET", f"/preapproval/{subscription_id}")
    if str(subscription.get("id")) != subscription_id:
        raise MercadoPagoError("Assinatura divergente.")
    try:
        checkout_id = uuid.UUID(str(subscription.get("external_reference")))
    except (TypeError, ValueError):
        raise MercadoPagoError("Referência de assinatura inválida.") from None
    checkout = BillingCheckout.objects.select_related("user").filter(pk=checkout_id).first()
    if checkout is None:
        return False
    terms = subscription.get("auto_recurring") or {}
    if (checkout.provider != BillingCheckout.Provider.MERCADO_PAGO
            or checkout.payment_environment != mode()
            or checkout.mercado_pago_subscription_id != subscription_id
            or str(subscription.get("payer_email", "")).lower() != checkout.user.email.lower()
            or terms.get("currency_id") != "BRL" or terms.get("frequency") != 1
            or terms.get("frequency_type") != "months"
            or _amount(terms.get("transaction_amount")) != checkout.amount):
        raise MercadoPagoError("Dados da assinatura divergentes.")
    paid = _approved_payment(client, subscription_id, checkout)
    last_refunded = False
    if checkout.last_payment_id and (not paid or paid[1] != checkout.last_payment_id):
        old_payment = client.request("GET", f"/v1/payments/{checkout.last_payment_id}")
        last_refunded = (old_payment.get("status") in {"refunded", "charged_back"}
                         and (not paid or checkout.last_due_date and paid[0].date() <= checkout.last_due_date))
    state = subscription.get("status")
    with transaction.atomic():
        checkout = BillingCheckout.objects.select_for_update().get(pk=checkout_id)
        if event_id and BillingEvent.objects.filter(event_id=event_id).exists():
            return True
        if last_refunded and checkout.status == BillingCheckout.Status.PAID:
            checkout.status = BillingCheckout.Status.REVOKED
            checkout.cancel_access_until = None
            if checkout.kind in COMPANY_KINDS:
                Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
        elif paid and state == "authorized":
            paid_at, payment_id = paid
            checkout.last_payment_id = payment_id
            checkout.last_due_date = paid_at.date()
            next_due = _month_after(paid_at.date())
            checkout.overdue_since = (timezone.make_aware(datetime.combine(next_due, time.min))
                                      if next_due < timezone.localdate() else None)
            if checkout.status in {BillingCheckout.Status.PENDING, BillingCheckout.Status.REVIEW}:
                checkout.status = BillingCheckout.Status.PAID
                checkout.paid_at = paid_at
                if checkout.kind in COMPANY_KINDS:
                    Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.ACTIVE)
                if checkout.kind == BillingCheckout.Kind.FIRST_COMPANY and checkout.user.billing_customer.email_verified_at:
                    checkout.user.is_active = True
                    checkout.user.save(update_fields=["is_active"])
        elif state in {"canceled", "paused"} and checkout.status == BillingCheckout.Status.PAID:
            checkout.status = BillingCheckout.Status.REVOKED
            if checkout.kind in COMPANY_KINDS:
                Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
        elif not paid and checkout.status == BillingCheckout.Status.PAID:
            checkout.status = BillingCheckout.Status.REVOKED
            if checkout.kind in COMPANY_KINDS:
                Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
        elif state == "canceled" and checkout.status == BillingCheckout.Status.PENDING:
            checkout.status = BillingCheckout.Status.CANCELLED
        checkout.save(update_fields=["status", "paid_at", "last_payment_id", "last_due_date", "overdue_since", "cancel_access_until", "updated_at"])
        if checkout.kind == BillingCheckout.Kind.EXTRA_UNIT and checkout.status == BillingCheckout.Status.PAID and not checkout.business_unit_id:
            from django.utils.text import slugify
            from .business_units import create_unit
            slug = (slugify(checkout.unit_name)[:60].strip("-") or "unidade") + "-" + uuid.uuid4().hex[:8]
            create_unit(checkout.company, checkout.user, name=checkout.unit_name, slug=slug, paid_checkout=checkout)
        if event_id:
            BillingEvent.objects.create(event_id=event_id, event_type=event_type[:80], checkout=checkout)
    return True


def cancel(checkout):
    from .billing import BillingProviderError

    if checkout.status != BillingCheckout.Status.PAID or not checkout.mercado_pago_subscription_id:
        raise BillingProviderError("Assinatura ainda não conciliada com o Mercado Pago.")
    try:
        reconcile(checkout.mercado_pago_subscription_id)
        checkout.refresh_from_db()
        if checkout.status != BillingCheckout.Status.PAID or not checkout.last_due_date:
            raise MercadoPagoError("Período pago não confirmado.")
        until = timezone.make_aware(datetime.combine(_month_after(checkout.last_due_date), time.min))
        if until <= timezone.now():
            raise MercadoPagoError("Período pago já encerrado.")
        with transaction.atomic():
            locked = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
            if locked.cancel_requested_at:
                raise MercadoPagoError("Cancelamento em conciliação.")
            locked.cancel_requested_at = timezone.now()
            locked.cancel_access_until = until
            locked.save(update_fields=["cancel_requested_at", "cancel_access_until", "updated_at"])
        result = MercadoPagoClient().request("PUT", f"/preapproval/{checkout.mercado_pago_subscription_id}", json={"status": "canceled"})
        if result.get("status") != "canceled" or str(result.get("id")) != checkout.mercado_pago_subscription_id:
            raise MercadoPagoError("Cancelamento não confirmado.")
        with transaction.atomic():
            locked = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
            locked.status = BillingCheckout.Status.REVOKED
            locked.cancel_confirmed_at = timezone.now()
            locked.save(update_fields=["status", "cancel_confirmed_at", "updated_at"])
        return locked
    except MercadoPagoError as exc:
        raise BillingProviderError(str(exc), definitive=exc.definitive) from None


def verify_signature(*, signature, request_id, data_id):
    try:
        fields = dict(part.split("=", 1) for part in signature.split(","))
        timestamp = int(fields["ts"])
        digest = fields["v1"]
    except (ValueError, KeyError):
        return False
    if not request_id or not data_id or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
        return False
    if abs(timezone.now().timestamp() - timestamp) > 300:
        return False
    manifest = f"id:{data_id.lower()};request-id:{request_id};ts:{timestamp};"
    expected = hmac.new(settings.MERCADO_PAGO_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest.lower(), expected)
