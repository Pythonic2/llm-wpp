"""Asaas hosted recurring checkout. Provider responses are verified before granting access."""

import calendar
import hmac
import logging
import re
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import BillingCheckout, BillingEvent, Company

logger = logging.getLogger(__name__)


class AsaasError(Exception):
    def __init__(self, message="Não foi possível confirmar a operação no Asaas.", *, definitive=False):
        super().__init__(message)
        self.definitive = definitive


def mode():
    base = settings.ASAAS_BASE_URL
    if base not in {"https://api.asaas.com/v3", "https://api-sandbox.asaas.com/v3"}:
        raise AsaasError("Ambiente Asaas inválido.")
    if base == "https://api.asaas.com/v3" and not settings.ASAAS_ALLOW_PRODUCTION:
        raise AsaasError("Asaas de produção não autorizado.")
    return "production" if base == "https://api.asaas.com/v3" else "sandbox"


class AsaasClient:
    def __init__(self):
        self.environment = mode()
        self.key = settings.ASAAS_API_KEY
        if not self.key or not settings.ASAAS_WEBHOOK_AUTH_TOKEN:
            raise AsaasError("Integração Asaas não configurada.")
        if self.environment == "production" and not self.key.startswith("$aact_prod_"):
            raise AsaasError("Chave Asaas incompatível com produção.")
        if self.environment == "sandbox" and self.key.startswith("$aact_prod_"):
            raise AsaasError("Chave Asaas incompatível com sandbox.")

    def request(self, method, path, *, json=None, params=None):
        if not path.startswith(("/checkouts", "/customers", "/payments", "/subscriptions")):
            raise AsaasError("Operação Asaas inválida.")
        try:
            response = httpx.request(
                method, f"{settings.ASAAS_BASE_URL}{path}", json=json, params=params, timeout=12,
                headers={"access_token": self.key, "User-Agent": "GestTechCRM/1.0", "Accept": "application/json"},
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("response")
            return payload
        except httpx.HTTPStatusError as exc:
            raise AsaasError(definitive=exc.response.status_code in {400, 401, 403, 404, 422}) from None
        except (httpx.HTTPError, ValueError):
            raise AsaasError() from None


def _amount(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("-1")


def _month_after(day):
    year = day.year + (day.month == 12)
    month = 1 if day.month == 12 else day.month + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def _link(checkout_id):
    host = "asaas.com" if mode() == "production" else "sandbox.asaas.com"
    return f"https://{host}/checkoutSession/show?id={checkout_id}"


def _invoice_link(value):
    if not value:
        return ""
    parsed = urlsplit(str(value))
    allowed = {"asaas.com", "www.asaas.com"} if mode() == "production" else {"sandbox.asaas.com"}
    if (parsed.scheme != "https" or parsed.netloc not in allowed
            or not re.fullmatch(r"/(?:[A-Za-z0-9]+/)?i/[A-Za-z0-9_-]+/?", parsed.path)):
        raise AsaasError("Link de cobrança Asaas inválido.")
    return str(value)


def _status_url(checkout):
    base = settings.GESTTECH_PUBLIC_URL.rstrip("/")
    if not base.startswith("https://") and not settings.DEBUG:
        raise AsaasError("URL pública HTTPS não configurada.")
    return f"{base}/checkout/status?{urlencode({'token': str(checkout.status_token)})}"


def _payload(checkout):
    callback = _status_url(checkout)
    label = {
        BillingCheckout.Kind.FIRST_COMPANY: "Gest Tech - primeira empresa",
        BillingCheckout.Kind.EXTRA_COMPANY: "Gest Tech - empresa adicional",
        BillingCheckout.Kind.EXTRA_UNIT: "Gest Tech - unidade adicional",
        BillingCheckout.Kind.EXTRA_NUMBER: "Gest Tech - número adicional",
    }[checkout.kind]
    due = timezone.localtime(timezone.now() + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "billingTypes": ["CREDIT_CARD"], "chargeTypes": ["RECURRENT"],
        "minutesToExpire": 60, "externalReference": str(checkout.pk),
        "callback": {"successUrl": callback, "cancelUrl": callback, "expiredUrl": callback},
        "items": [{"name": label, "description": "Assinatura mensal Gest Tech", "quantity": 1, "value": float(checkout.amount)}],
        "subscription": {"cycle": "MONTHLY", "nextDueDate": due},
    }


def provision(checkout, *, tax_id=None):
    from .billing import BillingProviderError

    try:
        environment = mode()
    except AsaasError as exc:
        raise BillingProviderError(str(exc)) from None
    if environment == "sandbox" and not settings.DEBUG:
        raise BillingProviderError("Cobrança de teste indisponível neste ambiente público.")
    with transaction.atomic():
        checkout = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
        if checkout.provider != BillingCheckout.Provider.ASAAS or checkout.payment_environment != environment:
            raise BillingProviderError("Ambiente de pagamento divergente.")
        if checkout.asaas_checkout_id or checkout.asaas_subscription_id:
            return checkout
        if checkout.checkout_started_at:
            raise BillingProviderError("Compra em conciliação. Contate o suporte.")
        try:
            client = AsaasClient()
            if checkout.payment_method == BillingCheckout.PaymentMethod.PIX:
                if not tax_id or not re.fullmatch(r"\d{11}|\d{14}", tax_id):
                    raise AsaasError("Informe CPF ou CNPJ válido para pagar por Pix.", definitive=True)
                callback_url = _status_url(checkout)
                payload = None
            else:
                payload = _payload(checkout)
        except AsaasError as exc:
            raise BillingProviderError(str(exc)) from None
        checkout.checkout_started_at = timezone.now()
        checkout.save(update_fields=["checkout_started_at", "updated_at"])
    try:
        if checkout.payment_method == BillingCheckout.PaymentMethod.PIX:
            if checkout.asaas_customer_id:
                customer_id = checkout.asaas_customer_id
                customer = client.request("GET", f"/customers/{customer_id}")
                if customer.get("id") != customer_id or customer.get("externalReference") != str(checkout.pk):
                    raise AsaasError("Cliente Asaas divergente.")
                if customer.get("notificationDisabled") is not True:
                    updated = client.request("PUT", f"/customers/{customer_id}", json={"notificationDisabled": True})
                    if updated.get("id") != customer_id or updated.get("notificationDisabled") is not True:
                        raise AsaasError("Notificações Asaas não desativadas.")
            else:
                customer = client.request("POST", "/customers", json={
                    "name": checkout.user.billing_customer.full_name,
                    "cpfCnpj": tax_id, "notificationDisabled": True,
                    "externalReference": str(checkout.pk),
                })
                customer_id = str(customer.get("id") or "")
                if not re.fullmatch(r"cus_[A-Za-z0-9]+", customer_id):
                    raise AsaasError("Cliente Asaas inválido.")
                BillingCheckout.objects.filter(pk=checkout.pk).update(asaas_customer_id=customer_id)
                checkout.asaas_customer_id = customer_id
            response = client.request("POST", "/subscriptions", json={
                "customer": customer_id, "billingType": "PIX", "value": float(checkout.amount),
                "nextDueDate": timezone.localdate().isoformat(), "cycle": "MONTHLY",
                "description": "Assinatura mensal Gest Tech",
                "externalReference": str(checkout.pk),
                "callback": {"successUrl": callback_url, "autoRedirect": True},
                "pixAutomaticAuthorizationMode": "DISABLED",
            })
            subscription_id = str(response.get("id") or "")
            if (not re.fullmatch(r"sub_[A-Za-z0-9]+", subscription_id)
                    or response.get("customer") != customer_id
                    or response.get("billingType") != "PIX"
                    or response.get("cycle") != "MONTHLY"
                    or response.get("externalReference") != str(checkout.pk)
                    or _amount(response.get("value")) != checkout.amount
                    or response.get("pixAutomaticAuthorizationMode") != "DISABLED"):
                raise AsaasError("Assinatura Asaas inválida.")
        else:
            response = client.request("POST", "/checkouts", json=payload)
            checkout_id = str(uuid.UUID(str(response.get("id"))))
    except (AsaasError, TypeError, ValueError) as exc:
        definitive = isinstance(exc, AsaasError) and exc.definitive
        BillingCheckout.objects.filter(pk=checkout.pk, status=BillingCheckout.Status.PENDING).update(
            checkout_started_at=None if definitive else checkout.checkout_started_at,
            status=BillingCheckout.Status.PENDING if definitive else BillingCheckout.Status.REVIEW,
        )
        raise BillingProviderError("Não foi possível confirmar o checkout Asaas.", definitive=definitive) from None
    if checkout.payment_method == BillingCheckout.PaymentMethod.PIX:
        checkout.asaas_subscription_id = subscription_id
        checkout.save(update_fields=["asaas_customer_id", "asaas_subscription_id", "updated_at"])
        try:
            reconcile(checkout.pk)
            checkout.refresh_from_db()
        except AsaasError:
            logger.warning("Primeira cobrança Pix aguarda conciliação.")
        if not checkout.checkout_url and checkout.status == BillingCheckout.Status.PENDING:
            try:
                from .tasks import reconcile_asaas_checkout
                reconcile_asaas_checkout.apply_async(args=[str(checkout.pk)], countdown=30)
            except Exception:
                logger.warning("Tarefa de conciliação Pix não enfileirada.")
    else:
        checkout.asaas_checkout_id = checkout_id
        checkout.checkout_url = _link(checkout_id)
        checkout.save(update_fields=["asaas_checkout_id", "checkout_url", "updated_at"])
    return checkout


def _confirmed_payment(client, checkout):
    result = client.request("GET", "/payments", params={"checkoutSession": checkout.asaas_checkout_id, "limit": 100})
    rows = result.get("data")
    if not isinstance(rows, list) or result.get("hasMore"):
        raise AsaasError("Cobranças Asaas não conciliadas.")
    confirmed = [row for row in rows if isinstance(row, dict) and row.get("checkoutSession") == checkout.asaas_checkout_id
                 and row.get("status") in {"CONFIRMED", "RECEIVED"} and _amount(row.get("value")) == checkout.amount
                 and re.fullmatch(r"sub_[A-Za-z0-9]+", str(row.get("subscription") or ""))]
    if len({row["subscription"] for row in confirmed}) > 1:
        raise AsaasError("Assinaturas Asaas divergentes.")
    return max(confirmed, key=lambda row: str(row.get("dateCreated") or ""), default=None)


def _latest_subscription_payment(client, subscription_id, customer_id, amount):
    result = client.request("GET", "/payments", params={"subscription": subscription_id, "limit": 100})
    rows = result.get("data")
    if not isinstance(rows, list) or result.get("hasMore"):
        raise AsaasError("Cobranças Asaas não conciliadas.")
    matching = [row for row in rows if isinstance(row, dict) and row.get("subscription") == subscription_id
                and row.get("customer") == customer_id and _amount(row.get("value")) == amount]
    if len(matching) != len(rows):
        raise AsaasError("Cobranças Asaas divergentes.")
    return max(matching, key=lambda row: (str(row.get("dueDate") or ""), str(row.get("id") or "")), default=None)


def pix_instruction(checkout):
    """Return only the Pix instruction for this checkout's verified, unpaid charge."""
    if (checkout.provider != BillingCheckout.Provider.ASAAS
            or checkout.payment_method != BillingCheckout.PaymentMethod.PIX
            or checkout.status != BillingCheckout.Status.PENDING
            or checkout.payment_environment != mode()
            or not checkout.asaas_subscription_id or not checkout.asaas_customer_id):
        return None
    client = AsaasClient()
    subscription = client.request("GET", f"/subscriptions/{checkout.asaas_subscription_id}")
    if (subscription.get("id") != checkout.asaas_subscription_id
            or subscription.get("customer") != checkout.asaas_customer_id
            or subscription.get("billingType") != "PIX"
            or subscription.get("cycle") != "MONTHLY"
            or subscription.get("externalReference") != str(checkout.pk)
            or _amount(subscription.get("value")) != checkout.amount
            or subscription.get("status") != "ACTIVE"):
        raise AsaasError("Assinatura Pix divergente.")
    result = client.request("GET", "/payments", params={"subscription": checkout.asaas_subscription_id, "limit": 100})
    rows = result.get("data")
    if not isinstance(rows, list) or result.get("hasMore"):
        raise AsaasError("Cobranças Pix não conciliadas.")
    if any(not isinstance(row, dict) or row.get("subscription") != checkout.asaas_subscription_id
           or row.get("customer") != checkout.asaas_customer_id or row.get("billingType") != "PIX"
           or _amount(row.get("value")) != checkout.amount for row in rows):
        raise AsaasError("Cobranças Pix divergentes.")
    pending = [row for row in rows if row.get("status") in {"PENDING", "OVERDUE"}]
    payment = max(pending, key=lambda row: (str(row.get("dueDate") or ""), str(row.get("id") or "")), default=None)
    if payment is None:
        return None
    payment_id = str(payment.get("id") or "")
    if not re.fullmatch(r"pay_[A-Za-z0-9_-]+", payment_id):
        raise AsaasError("Cobrança Pix inválida.")
    result = client.request("GET", f"/payments/{payment_id}/pixQrCode")
    image, payload = result.get("encodedImage"), result.get("payload")
    if (not isinstance(image, str) or not re.fullmatch(r"[A-Za-z0-9+/=]+", image)
            or len(image) > 300_000 or not isinstance(payload, str)
            or not 30 <= len(payload) <= 5_000):
        raise AsaasError("QR Code Pix indisponível.")
    return {"encoded_image": image, "payload": payload,
            "expiration_date": str(result.get("expirationDate") or "")[:32]}


def reconcile(checkout_id, *, event_id=None, event_type="reconcile"):
    """Check payment and subscription with Asaas; event body alone never grants access."""
    checkout = BillingCheckout.objects.filter(pk=checkout_id, provider=BillingCheckout.Provider.ASAAS).first()
    if (checkout is None or checkout.payment_environment != mode()
            or not (checkout.asaas_checkout_id or checkout.asaas_subscription_id)):
        return False
    client = AsaasClient()
    subscription = None
    latest = None
    if checkout.payment_method == BillingCheckout.PaymentMethod.PIX:
        if not checkout.asaas_customer_id or not checkout.asaas_subscription_id:
            raise AsaasError("Assinatura Pix sem cliente Asaas.")
        subscription = client.request("GET", f"/subscriptions/{checkout.asaas_subscription_id}")
        if (subscription.get("id") != checkout.asaas_subscription_id
                or subscription.get("customer") != checkout.asaas_customer_id
                or subscription.get("billingType") != "PIX"
                or subscription.get("cycle") != "MONTHLY"
                or subscription.get("externalReference") != str(checkout.pk)
                or _amount(subscription.get("value")) != checkout.amount):
            raise AsaasError("Dados da assinatura Pix divergentes.")
        result = client.request("GET", "/payments", params={"subscription": checkout.asaas_subscription_id, "limit": 100})
        rows = result.get("data")
        if not isinstance(rows, list) or result.get("hasMore"):
            raise AsaasError("Cobranças Pix não conciliadas.")
        if any(not isinstance(row, dict) or row.get("subscription") != checkout.asaas_subscription_id
               or row.get("customer") != checkout.asaas_customer_id
               or row.get("billingType") != "PIX" or _amount(row.get("value")) != checkout.amount for row in rows):
            raise AsaasError("Cobranças Pix divergentes.")
        latest = max(rows, key=lambda row: (str(row.get("dueDate") or ""), str(row.get("id") or "")), default=None)
        paid = max((row for row in rows if row.get("status") in {"CONFIRMED", "RECEIVED"}),
                   key=lambda row: (str(row.get("dueDate") or ""), str(row.get("id") or "")), default=None)
        invoice = _invoice_link(latest.get("invoiceUrl")) if latest and latest.get("status") in {"PENDING", "OVERDUE"} else ""
    else:
        if not checkout.asaas_checkout_id:
            raise AsaasError("Checkout Asaas ausente.")
        paid = _confirmed_payment(client, checkout)
        if event_type == "CHECKOUT_PAID" and paid is None:
            raise AsaasError("Pagamento Asaas ainda não confirmado.")
    if paid and checkout.payment_method == BillingCheckout.PaymentMethod.CREDIT_CARD:
        subscription = client.request("GET", f"/subscriptions/{paid['subscription']}")
        if (str(subscription.get("id")) != str(paid["subscription"])
                or subscription.get("cycle") != "MONTHLY"
                or _amount(subscription.get("value")) != checkout.amount
                or subscription.get("customer") != paid.get("customer")):
            raise AsaasError("Dados da assinatura Asaas divergentes.")
        latest = _latest_subscription_payment(client, paid["subscription"], paid.get("customer"), checkout.amount)
        if latest is None:
            raise AsaasError("Cobranças Asaas não conciliadas.")
    with transaction.atomic():
        checkout = BillingCheckout.objects.select_for_update().get(pk=checkout_id)
        if event_id and BillingEvent.objects.filter(event_id=event_id).exists():
            return True
        if checkout.payment_method == BillingCheckout.PaymentMethod.PIX:
            checkout.checkout_url = invoice
        if paid and subscription.get("status") == "ACTIVE":
            if checkout.asaas_subscription_id and checkout.asaas_subscription_id != paid["subscription"]:
                raise AsaasError("Assinatura Asaas divergente.")
            checkout.asaas_subscription_id = paid["subscription"]
            try:
                due_date = datetime.fromisoformat(str(latest["dueDate"])[:10]).date()
            except (KeyError, ValueError):
                raise AsaasError("Vencimento Asaas inválido.") from None
            if checkout.last_due_date is None or due_date >= checkout.last_due_date:
                checkout.last_due_date = due_date
                if latest.get("status") in {"CONFIRMED", "RECEIVED"}:
                    checkout.last_payment_id = str(latest.get("id") or "")[:80]
                    checkout.overdue_since = None
                elif latest.get("status") in {"OVERDUE", "PENDING"} and due_date < timezone.localdate():
                    checkout.overdue_since = timezone.make_aware(datetime.combine(due_date, time.min))
                elif latest.get("status") in {"REFUNDED", "CHARGEBACK_REQUESTED", "CHARGEBACK_DISPUTE"}:
                    checkout.status = BillingCheckout.Status.REVOKED
                    if checkout.kind in {BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY}:
                        Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
            if checkout.status in {BillingCheckout.Status.PENDING, BillingCheckout.Status.REVIEW}:
                checkout.status = BillingCheckout.Status.PAID
                checkout.paid_at = timezone.now()
                if checkout.kind in {BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY}:
                    Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.ACTIVE)
                if checkout.kind == BillingCheckout.Kind.FIRST_COMPANY and checkout.user.billing_customer.email_verified_at:
                    checkout.user.is_active = True
                    checkout.user.save(update_fields=["is_active"])
        elif paid is None and checkout.status == BillingCheckout.Status.PAID:
            checkout.status = BillingCheckout.Status.REVOKED
            if checkout.kind in {BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY}:
                Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
        elif paid and subscription.get("status") != "ACTIVE" and checkout.status == BillingCheckout.Status.PAID:
            checkout.status = BillingCheckout.Status.REVOKED
            if checkout.kind in {BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY}:
                Company.objects.filter(pk=checkout.company_id).update(billing_status=Company.BillingStatus.SUSPENDED)
        checkout.save(update_fields=["asaas_subscription_id", "last_payment_id", "last_due_date", "overdue_since", "checkout_url", "status", "paid_at", "updated_at"])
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

    if checkout.status != BillingCheckout.Status.PAID or not checkout.asaas_subscription_id:
        raise BillingProviderError("Assinatura ainda não conciliada com o Asaas.")
    try:
        reconcile(checkout.pk)
        checkout.refresh_from_db()
        if checkout.status != BillingCheckout.Status.PAID or not checkout.last_payment_id:
            raise AsaasError("Período pago não confirmado.")
        payment = AsaasClient().request("GET", f"/payments/{checkout.last_payment_id}")
        if (str(payment.get("id")) != checkout.last_payment_id
                or payment.get("subscription") != checkout.asaas_subscription_id
                or payment.get("status") not in {"CONFIRMED", "RECEIVED"}
                or _amount(payment.get("value")) != checkout.amount):
            raise AsaasError("Período pago divergente.")
        try:
            paid_due_date = datetime.fromisoformat(str(payment["dueDate"])[:10]).date()
        except (KeyError, ValueError):
            raise AsaasError("Vencimento Asaas inválido.") from None
        until = timezone.make_aware(datetime.combine(_month_after(paid_due_date), time.min))
        if until <= timezone.now():
            raise AsaasError("Período pago já encerrado.")
        with transaction.atomic():
            locked = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
            if locked.cancel_requested_at:
                raise AsaasError("Cancelamento em conciliação.")
            locked.cancel_requested_at = timezone.now()
            locked.cancel_access_until = until
            locked.save(update_fields=["cancel_requested_at", "cancel_access_until", "updated_at"])
        result = AsaasClient().request("DELETE", f"/subscriptions/{checkout.asaas_subscription_id}")
        if result.get("deleted") is not True:
            raise AsaasError("Cancelamento Asaas não confirmado.")
        with transaction.atomic():
            locked = BillingCheckout.objects.select_for_update().get(pk=checkout.pk)
            locked.status = BillingCheckout.Status.REVOKED
            locked.cancel_confirmed_at = timezone.now()
            locked.save(update_fields=["status", "cancel_confirmed_at", "updated_at"])
        return locked
    except AsaasError as exc:
        raise BillingProviderError(str(exc), definitive=exc.definitive) from None


def authentic_webhook(token):
    expected = settings.ASAAS_WEBHOOK_AUTH_TOKEN
    return bool(expected and hmac.compare_digest(str(token), expected))
