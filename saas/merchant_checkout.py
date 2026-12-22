"""Explicit merchant checkout creation, WhatsApp delivery and verified sale recording."""

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .merchant_providers import MerchantProviderError, _amount, asaas_request, create_checkout, mercado_request, unseal
from .models import (CatalogItem, CatalogPurchase, Contact, MerchantCheckout, MerchantPaymentConnection, Message, Order,
                     PaymentMethod, Sale, SaleLine, SalePayment, SaleEvent, Conversation)
from .order_review import validate_approved_lines
from .events import queue_change
from .services import customer_service_window, send_whatsapp_text

logger = logging.getLogger(__name__)


def public_url(checkout):
    base = settings.GESTTECH_PUBLIC_URL.rstrip("/")
    if not base.startswith("https://") and not settings.DEBUG:
        raise ValidationError({"detail": "URL pública HTTPS não configurada."})
    return f"{base}/order/{checkout.public_token}"


def ensure_checkout(order):
    with transaction.atomic():
        order = Order.objects.select_for_update().select_related("conversation").get(pk=order.pk)
        if order.status != Order.Status.APPROVED:
            raise ValidationError({"detail": "Aprove o pedido antes de gerar o checkout."})
        validate_approved_lines(order)
        if order.total is None or order.total <= 0:
            raise ValidationError({"total": "Total inválido."})
        if order.payment_expires_at and order.payment_expires_at <= timezone.now():
            raise ValidationError({"payment_expires_at": "Cobrança expirada."})
        if order.payment_provider == MerchantPaymentConnection.Provider.ASAAS and not settings.MERCHANT_ASAAS_ENABLED:
            raise ValidationError({"payment_provider": "Integração comercial Asaas ainda indisponível."})
        connection = MerchantPaymentConnection.objects.filter(company=order.company, provider=order.payment_provider,
                                                               state=MerchantPaymentConnection.State.CONNECTED).first()
        if connection is None:
            raise ValidationError({"payment_provider": "Conecte a conta financeira desta empresa."})
        if connection.environment == "production" and not settings.MERCHANT_PAYMENTS_ALLOW_PRODUCTION:
            raise ValidationError({"detail": "Cobranças de produção ainda não habilitadas; sua conta pode ser conectada para validação."})
        checkout = MerchantCheckout.objects.select_for_update().filter(order=order).first()
        if checkout:
            reusable = checkout.state in {MerchantCheckout.State.EXPIRED, MerchantCheckout.State.CANCELLED}
            if not reusable and (checkout.connection_id != connection.pk or checkout.amount != order.total):
                raise ValidationError({"detail": "Cobrança divergente; solicite conciliação."})
            if checkout.state == MerchantCheckout.State.READY and (
                order.payment_expires_at and order.payment_expires_at <= timezone.now()
                or connection.provider == "asaas" and checkout.created_at + timedelta(hours=24) <= timezone.now()
            ):
                checkout.state = MerchantCheckout.State.EXPIRED
                checkout.save(update_fields=["state", "updated_at"])
            if checkout.state in {MerchantCheckout.State.EXPIRED, MerchantCheckout.State.CANCELLED}:
                checkout.state = MerchantCheckout.State.CREATING
                checkout.public_token = uuid.uuid4()
                checkout.provider_reference = ""
                checkout.provider_url = ""
                checkout.payment_id = ""
                checkout.paid_at = None
                checkout.amount = order.total
                checkout.connection = connection
                checkout.save(update_fields=["state", "public_token", "provider_reference", "provider_url",
                                             "payment_id", "paid_at", "amount", "connection", "updated_at"])
            elif checkout.state in {MerchantCheckout.State.READY, MerchantCheckout.State.PAID}:
                return checkout
            else:
                raise ValidationError({"detail": "Cobrança em conciliação; verifique o pagamento antes de tentar novamente."})
        else:
            checkout = MerchantCheckout.objects.create(order=order, connection=connection, amount=order.total)
    try:
        reference, url = create_checkout(checkout)
    except MerchantProviderError:
        MerchantCheckout.objects.filter(pk=checkout.pk, state=MerchantCheckout.State.CREATING).update(state=MerchantCheckout.State.REVIEW)
        raise
    with transaction.atomic():
        checkout = MerchantCheckout.objects.select_for_update().get(pk=checkout.pk)
        checkout.provider_reference, checkout.provider_url, checkout.state = reference, url, MerchantCheckout.State.READY
        checkout.save(update_fields=["provider_reference", "provider_url", "state", "updated_at"])
    return checkout


def message_text(order, checkout):
    lines = [f"Olá, {order.conversation.contact.name or 'cliente'}! Seu pedido foi conferido e está pronto para pagamento.", "", "Confira os itens:"]
    if checkout.connection.environment == "sandbox":
        lines.insert(0, "PEDIDO DE TESTE — sem cobrança real.")
    for item in order.items:
        lines.append(f"• {item['quantity']} × {item['name']} — R$ {item['line_total']}")
    if order.discount_amount:
        lines.append(f"Desconto: R$ {order.discount_amount}")
    if order.shipping_amount:
        lines.append(f"Frete/deslocamento: R$ {order.shipping_amount}")
    if order.surcharge_amount:
        lines.append(f"Acréscimos: R$ {order.surcharge_amount}")
    lines += [f"Total: R$ {order.total}",
              f"Pagamento: {'Pix' if order.payment_method == 'pix' else f'cartão em até {order.installments}x'}.",
              "", "Confira e pague com segurança:", public_url(checkout)]
    return "\n".join(lines)


def send_order_checkout(order, checkout, *, resend=False):
    with transaction.atomic():
        order = Order.objects.select_for_update().select_related("conversation__contact", "conversation__whatsapp_number").get(pk=order.pk)
        if checkout.state != MerchantCheckout.State.READY:
            raise ValidationError({"detail": "Checkout indisponível para envio."})
        if order.customer_notice_status == Order.CustomerNoticeStatus.SENDING:
            return order
        if order.customer_notice_status == Order.CustomerNoticeStatus.SENT and not resend:
            return order
        if resend and order.customer_notice_status == Order.CustomerNoticeStatus.SENT and order.customer_notice_sent_at and order.customer_notice_sent_at + timedelta(seconds=30) > timezone.now():
            raise ValidationError({"detail": "Aguarde 30 segundos antes de reenviar o pedido."})
        if order.customer_notice_status == Order.CustomerNoticeStatus.UNKNOWN:
            raise ValidationError({"detail": "Resultado do envio incerto; confira a conversa antes de tentar novamente."})
        if not customer_service_window(order.conversation)[0]:
            order.customer_notice_status = Order.CustomerNoticeStatus.BLOCKED
            order.customer_notice_error = "Janela de 24 horas encerrada; use um template aprovado."
            order.save(update_fields=["customer_notice_status", "customer_notice_error", "updated_at"])
            queue_change(company_id=order.company_id, kind="order")
            return order
        text = message_text(order, checkout)
        key = f"merchant-order:{order.pk}"
        if resend and order.customer_notice_status == Order.CustomerNoticeStatus.SENT:
            attempts = Message.objects.filter(conversation=order.conversation, idempotency_key__startswith=f"{key}:resend-").count()
            key = f"{key}:resend-{attempts + 1}"
        outgoing, _ = Message.objects.get_or_create(
            idempotency_key=key,
            defaults={"company": order.company, "conversation": order.conversation,
                      "external_id": f"merchant-pending:{uuid.uuid4()}", "direction": Message.Direction.OUTBOUND,
                      "message_type": "text", "text": text, "status": Message.Status.PENDING},
        )
        if outgoing.status in {Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ}:
            order.customer_notice_status = Order.CustomerNoticeStatus.SENT
            order.save(update_fields=["customer_notice_status", "updated_at"])
            return order
        outgoing.text = text
        outgoing.status = Message.Status.PENDING
        outgoing.save(update_fields=["text", "status"])
        order.customer_notice_status = Order.CustomerNoticeStatus.SENDING
        order.customer_notice_error = ""
        order.save(update_fields=["customer_notice_status", "customer_notice_error", "updated_at"])
        queue_change(company_id=order.company_id, kind="order")
    try:
        external_id = send_whatsapp_text(order.conversation.whatsapp_number, order.conversation.contact.wa_id, text)
    except Exception as exc:
        logger.warning("Falha no envio de pedido; order_id=%s", order.pk)
        definitive = isinstance(exc, ValueError) or isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500
        Order.objects.filter(pk=order.pk).update(
            customer_notice_status=Order.CustomerNoticeStatus.FAILED if definitive else Order.CustomerNoticeStatus.UNKNOWN,
            customer_notice_error="Envio rejeitado pelo WhatsApp." if definitive else "Resultado incerto; confira a conversa.",
        )
        if definitive:
            Message.objects.filter(pk=outgoing.pk).update(status=Message.Status.FAILED)
        queue_change(company_id=order.company_id, kind="order")
        return Order.objects.get(pk=order.pk)
    now = timezone.now()
    Message.objects.filter(pk=outgoing.pk).update(external_id=external_id, status=Message.Status.SENT, sent_at=now)
    Order.objects.filter(pk=order.pk).update(customer_notice_status=Order.CustomerNoticeStatus.SENT,
                                              customer_notice_error="", customer_notice_sent_at=now)
    Conversation.objects.filter(pk=order.conversation_id).update(last_message_at=now)
    queue_change(company_id=order.company_id, kind="order")
    return Order.objects.get(pk=order.pk)


def _sale_from_payment(checkout, receipts):
    order = checkout.order
    existing = Sale.objects.filter(order=order, status=Sale.Status.CONFIRMED).first()
    if existing:
        if existing.external_source != checkout.connection.provider or existing.external_reference != str(checkout.pk):
            raise MerchantProviderError("Pedido já possui outra venda; conciliação manual necessária.")
        sale = existing
    else:
        lines = order.items
        sale = Sale.objects.create(
            company=order.company, business_unit=order.business_unit, contact=order.conversation.contact,
            conversation=order.conversation, order=order, responsible=order.approved_by,
            responsible_name=(order.approved_by.get_full_name() or order.approved_by.username) if order.approved_by else "",
            confirmed_by=order.approved_by, sold_at=timezone.now(), subtotal=order.subtotal,
            discount_amount=order.discount_amount, total=order.total, attribution=Sale.Attribution.AI,
            ai_evidence_message=order.source_message, external_source=checkout.connection.provider,
            external_reference=str(checkout.pk), idempotency_key=f"merchant:{checkout.pk}", payload_hash=str(checkout.pk),
        )
        for line in lines:
            item = CatalogItem.objects.filter(pk=line["catalog_item_id"], company=order.company).first()
            SaleLine.objects.create(sale=sale, catalog_item=item, name=line["name"], kind=line["kind"],
                                    quantity=Decimal(line["quantity"]), unit=line["unit"],
                                    unit_price=Decimal(line["unit_price"]), discount_amount=Decimal(line["discount_amount"]),
                                    line_total=Decimal(line["line_total"]), unit_cost=item.unit_cost if item else None)
        SaleEvent.objects.create(sale=sale, actor=None, kind="merchant_payment_confirmed", details={"provider": checkout.connection.provider})
    return _record_receipts(checkout, sale, receipts)


def _catalog_sale(checkout, receipts):
    # Called under a checkout row lock. The guest contact was recorded when
    # checkout began, so payment updates the same customer history.
    company = checkout.connection.company
    contact = checkout.contact
    if contact is None:
        buyer = unseal(checkout.buyer_encrypted)
        from .scheduling import upsert_booking_contact

        contact = upsert_booking_contact(company, name=buyer["name"], phone=buyer["phone"])
        checkout.contact = contact
        checkout.save(update_fields=("contact", "updated_at"))
    sale = Sale.objects.create(
        company=company, business_unit=checkout.business_unit, contact=contact, sold_at=checkout.paid_at,
        subtotal=checkout.amount, total=checkout.amount, attribution=Sale.Attribution.EXTERNAL,
        attribution_note="Catálogo público", external_source=checkout.connection.provider,
        external_reference=str(checkout.pk), idempotency_key=f"merchant:{checkout.pk}", payload_hash=checkout.payload_hash,
    )
    for line in checkout.items:
        item = CatalogItem.objects.filter(company=company, business_unit=checkout.business_unit,
                                          pk=line["catalog_item_id"]).first()
        SaleLine.objects.create(sale=sale, catalog_item=item, name=line["name"], kind=line["kind"],
                                category_name=line["category_name"], unit=line["unit"], quantity=line["quantity"],
                                unit_price=line["unit_price"], line_total=line["line_total"], unit_cost=line["unit_cost"])
    SaleEvent.objects.create(sale=sale, actor=None, kind="merchant_payment_confirmed",
                             details={"provider": checkout.connection.provider, "origin": "catalog"})
    return _record_receipts(checkout, sale, receipts)


def _record_receipts(checkout, sale, receipts):
    for payment_id, amount, method, fee in receipts:
        SalePayment.objects.get_or_create(sale=sale, idempotency_key=f"merchant:{payment_id}", defaults={
            "kind": SalePayment.Kind.RECEIPT, "amount": amount, "occurred_at": timezone.now(),
            "method_name": method, "fee_amount": fee, "payload_hash": str(checkout.pk),
        })
    return sale


def _refund_payment(checkout, payment_id, amount, method):
    """Reverse only a receipt previously attributed to this checkout."""
    with transaction.atomic():
        sale = Sale.objects.select_for_update().filter(
            company_id=checkout.connection.company_id, external_source=checkout.connection.provider,
            order_id=None if isinstance(checkout, CatalogPurchase) else checkout.order_id,
            external_reference=str(checkout.pk), status__in=[Sale.Status.CONFIRMED, Sale.Status.CANCELLED],
        ).first()
        if sale is None:
            raise MerchantProviderError("Reembolso sem venda conciliada.")
        receipt = SalePayment.objects.filter(sale=sale, kind=SalePayment.Kind.RECEIPT,
                                             idempotency_key=f"merchant:{payment_id}").first()
        if receipt is None or receipt.amount != amount:
            raise MerchantProviderError("Reembolso divergente do recebimento.")
        SalePayment.objects.get_or_create(sale=sale, idempotency_key=f"merchant-refund:{payment_id}", defaults={
            "kind": SalePayment.Kind.REFUND, "amount": amount, "occurred_at": timezone.now(),
            "method_name": method, "related_receipt": receipt, "payload_hash": str(checkout.pk),
        })
        SaleEvent.objects.get_or_create(sale=sale, kind=f"merchant_refund:{payment_id}"[:32],
                                        defaults={"actor": None, "details": {"provider": checkout.connection.provider}})
        refunded_total = sum(sale.payments.filter(kind=SalePayment.Kind.REFUND).values_list("amount", flat=True), Decimal("0"))
        if refunded_total >= checkout.amount:
            sale.status = Sale.Status.CANCELLED
            sale.cancelled_at = timezone.now()
            sale.cancellation_reason = "Reembolso integral confirmado pelo provedor."
            sale.save(update_fields=["status", "cancelled_at", "cancellation_reason", "updated_at"])
            type(checkout).objects.filter(pk=checkout.pk).update(state=MerchantCheckout.State.REFUNDED)


def reconcile_asaas_checkout(checkout):
    result = asaas_request(checkout.connection, "GET", "/payments", params={"checkoutSession": checkout.provider_reference, "limit": 100})
    rows = result.get("data")
    if not isinstance(rows, list) or result.get("hasMore") or len(rows) > 100:
        raise MerchantProviderError("Cobranças Asaas ainda não conciliadas.")
    if not rows:
        return False
    expected_method = "PIX" if checkout.order.payment_method == "pix" else "CREDIT_CARD"
    if any(not isinstance(row, dict) or row.get("checkoutSession") != checkout.provider_reference
           or row.get("billingType") != expected_method or not str(row.get("id") or "").startswith("pay_")
           or _amount(row.get("value")) <= 0 for row in rows):
        raise MerchantProviderError("Cobranças Asaas divergentes.")
    if sum((_amount(row["value"]) for row in rows), Decimal("0")) != checkout.amount:
        raise MerchantProviderError("Total das cobranças Asaas divergente.")
    confirmed = [row for row in rows if row.get("status") in {"CONFIRMED", "RECEIVED"}]
    refunded = [row for row in rows if row.get("status") == "REFUNDED"]
    disputed = [row for row in rows if row.get("status") in {"CHARGEBACK_REQUESTED", "CHARGEBACK_DISPUTE"}]
    for row in refunded:
        _refund_payment(checkout, str(row["id"]), _amount(row["value"]), expected_method)
    if disputed:
        MerchantCheckout.objects.filter(pk=checkout.pk).update(state=MerchantCheckout.State.REVIEW)
        raise MerchantProviderError("Contestação de pagamento; conciliação manual necessária.")
    if not confirmed:
        return bool(refunded)
    receipts = []
    for row in confirmed:
        amount = _amount(row["value"])
        net = _amount(row.get("netValue"))
        receipts.append((str(row["id"]), amount, expected_method, amount - net if 0 <= net <= amount else None))
    with transaction.atomic():
        checkout = MerchantCheckout.objects.select_for_update().select_related("order__conversation__contact", "connection").get(pk=checkout.pk)
        new_payment = checkout.state != MerchantCheckout.State.PAID
        _sale_from_payment(checkout, receipts)
        checkout.state = MerchantCheckout.State.PAID
        checkout.payment_id = str(confirmed[0]["id"])
        if not checkout.paid_at:
            checkout.paid_at = timezone.now()
        checkout.save(update_fields=["state", "payment_id", "paid_at", "updated_at"])
    if new_payment and checkout.connection.send_payment_confirmation:
        send_payment_confirmation(checkout)
    return True


def refresh_mercado_payment(checkout):
    """Recover a missing notification using only the seller's own API and checkout reference."""
    connection = checkout.connection
    if (connection.provider != "mercado_pago" or connection.state != "connected"
            or connection.company_id != (checkout.business_unit.company_id if isinstance(checkout, CatalogPurchase) else checkout.order.company_id)):
        raise MerchantProviderError("Conta Mercado Pago indisponível para este pedido.")
    if checkout.payment_id:
        return reconcile_payment(checkout, checkout.payment_id)
    result = mercado_request(connection, "GET", "/v1/payments/search", params={
        "external_reference": str(checkout.pk), "sort": "date_created", "criteria": "desc", "limit": 50,
    })
    rows = result.get("results")
    paging = result.get("paging", {})
    if (not isinstance(rows, list) or not isinstance(paging, dict)
            or paging.get("total", len(rows)) != len(rows) or len(rows) > 50):
        raise MerchantProviderError("Consulta incompleta. Confira os pagamentos no Mercado Pago.")
    candidates = set()
    for row in rows:
        if (not isinstance(row, dict) or str(row.get("collector_id")) != connection.account_id
                or row.get("external_reference") != str(checkout.pk)):
            raise MerchantProviderError("O pagamento retornado não corresponde ao pedido.")
        if row.get("status") in {"approved", "in_mediation", "charged_back", "refunded"}:
            candidates.add(str(row.get("id") or ""))
    if not candidates:
        return False
    if len(candidates) > 1:
        raise MerchantProviderError("Vários pagamentos encontrados. Confira o pedido no Mercado Pago.")
    # Search is only a hint. Verify the individual payment before recording a sale.
    return reconcile_payment(checkout, candidates.pop())


def reconcile_payment(checkout, payment_id):
    connection = checkout.connection
    catalog = isinstance(checkout, CatalogPurchase)
    if catalog and (connection.provider != "mercado_pago" or connection.company_id != checkout.business_unit.company_id):
        raise MerchantProviderError("Compra sem conta válida.")
    expected_method = checkout.payment_method if catalog else checkout.order.payment_method
    if connection.provider == MerchantPaymentConnection.Provider.ASAAS:
        return reconcile_asaas_checkout(checkout)
    else:
        if not payment_id.isascii() or not payment_id.isdecimal() or len(payment_id) > 30:
            raise MerchantProviderError("Identificador de pagamento inválido.")
        payment = mercado_request(connection, "GET", f"/v1/payments/{payment_id}")
        if str(payment.get("collector_id")) != connection.account_id:
            raise MerchantProviderError("Pagamento pertence a outra conta vendedora.")
        if payment.get("status") not in {"approved", "refunded", "charged_back", "in_mediation"}:
            return False
        if payment.get("live_mode") is not (connection.environment == "production"):
            type(checkout).objects.filter(pk=checkout.pk).update(state=MerchantCheckout.State.REVIEW)
            raise MerchantProviderError("Ambiente do pagamento divergente; conciliação manual necessária.")
        if (payment.get("payment_type_id") != ("bank_transfer" if expected_method == "pix" else "credit_card")
                or expected_method == "pix" and payment.get("payment_method_id") != "pix"):
            type(checkout).objects.filter(pk=checkout.pk).update(state=MerchantCheckout.State.REVIEW)
            raise MerchantProviderError("Forma de pagamento divergente; conciliação manual necessária.")
        amount = _amount(payment.get("transaction_amount"))
        details = payment.get("transaction_details") or {}
        net = _amount(details.get("net_received_amount")) if isinstance(details, dict) else Decimal("-1")
        fee = amount - net if 0 <= net <= amount else None
        method = payment["payment_type_id"]
    if (str(payment.get("external_reference")) != str(checkout.pk)
            or amount != checkout.amount or str(payment.get("id")) != payment_id
            or payment.get("currency_id") != "BRL"):
        raise MerchantProviderError("Pagamento divergente; conciliação manual necessária.")
    if payment.get("status") == "refunded":
        if connection.environment == "sandbox":
            if checkout.payment_id != payment_id or checkout.state not in {MerchantCheckout.State.PAID, MerchantCheckout.State.REFUNDED}:
                raise MerchantProviderError("Reembolso de teste sem pagamento correspondente.")
            checkout.state = MerchantCheckout.State.REFUNDED
            checkout.save(update_fields=["state", "updated_at"])
            return True
        _refund_payment(checkout, payment_id, amount, method)
        return True
    if payment.get("status") in {"charged_back", "in_mediation"}:
        type(checkout).objects.filter(pk=checkout.pk).update(state=MerchantCheckout.State.REVIEW)
        raise MerchantProviderError("Pagamento contestado; conciliação manual necessária.")
    if payment.get("status") != "approved":
        return False
    with transaction.atomic():
        related = "business_unit" if catalog else "order__conversation__contact"
        checkout = type(checkout).objects.select_for_update(of=("self",)).select_related(related, "connection").get(pk=checkout.pk)
        if checkout.state == MerchantCheckout.State.PAID:
            if checkout.payment_id != payment_id:
                raise MerchantProviderError("Outro pagamento para o mesmo pedido; conciliação manual necessária.")
            return True
        if checkout.state != MerchantCheckout.State.READY:
            raise MerchantProviderError("Checkout não está pronto para pagamento.")
        checkout.state, checkout.payment_id, checkout.paid_at = MerchantCheckout.State.PAID, payment_id, timezone.now()
        if connection.environment == "production":
            record = _catalog_sale if catalog else _sale_from_payment
            record(checkout, [(payment_id, amount, method, fee)])
        fields = ["state", "payment_id", "paid_at", "updated_at"]
        if catalog:
            checkout.buyer_encrypted = ""
            fields.append("buyer_encrypted")
        checkout.save(update_fields=fields)
    if not catalog and connection.environment == "production" and connection.send_payment_confirmation:
        send_payment_confirmation(checkout)
    return True


def send_payment_confirmation(checkout):
    """A verified payment can trigger one best-effort, idempotent Meta notification."""
    order = checkout.order
    if not customer_service_window(order.conversation)[0]:
        return False
    with transaction.atomic():
        outgoing, created = Message.objects.get_or_create(
            idempotency_key=f"merchant-paid:{checkout.pk}",
            defaults={"company": order.company, "conversation": order.conversation,
                      "external_id": f"merchant-paid-pending:{checkout.pk}", "direction": Message.Direction.OUTBOUND,
                      "message_type": "text", "status": Message.Status.PENDING,
                      "text": (f"Olá, {order.conversation.contact.name or 'cliente'}! Recebemos a confirmação do pagamento "
                               f"do pedido {str(order.pk)[:8].upper()}, no valor de R$ {order.total}. Obrigado pela preferência!")},
        )
        if not created:
            return False
    try:
        external_id = send_whatsapp_text(order.conversation.whatsapp_number, order.conversation.contact.wa_id, outgoing.text)
    except Exception as exc:
        definitive = isinstance(exc, ValueError) or isinstance(exc, httpx.HTTPStatusError) and 400 <= exc.response.status_code < 500
        if definitive:
            Message.objects.filter(pk=outgoing.pk).update(status=Message.Status.FAILED)
        logger.warning("Confirmação de pagamento não enviada; order_id=%s", order.pk)
        return False
    now = timezone.now()
    Message.objects.filter(pk=outgoing.pk).update(external_id=external_id, status=Message.Status.SENT, sent_at=now)
    Conversation.objects.filter(pk=order.conversation_id).update(last_message_at=now)
    return True
