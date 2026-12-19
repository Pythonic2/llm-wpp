"""Canonical, human-reviewed order lines and amounts.

AI JSON is never trusted as a price or evidence source.
"""

import uuid
from decimal import Decimal, InvalidOperation

from rest_framework.exceptions import ValidationError

from .models import CatalogItem, Message


def decimal_value(value, field, *, positive=False):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: "Informe um valor numérico válido."}) from None
    if not amount.is_finite() or amount.as_tuple().exponent < -2 or amount < 0 or (positive and amount == 0) or amount > Decimal("9999999999.99"):
        raise ValidationError({field: "Valor fora do intervalo permitido ou com mais de duas casas decimais."})
    return amount


def parse_quantity(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({"quantity": "Quantidade inválida."}) from None
    if not quantity.is_finite() or quantity <= 0 or quantity > 999999 or quantity.as_tuple().exponent < -3:
        raise ValidationError({"quantity": "Quantidade inválida."})
    return quantity


def prepare_lines(order, submitted):
    if not isinstance(submitted, list) or not 1 <= len(submitted) <= 100:
        raise ValidationError({"items": "Informe de 1 a 100 itens."})
    unit_id = order.business_unit_id or order.conversation.business_unit_id
    if not unit_id:
        raise ValidationError({"business_unit_id": "Defina a unidade do pedido."})
    suggestions = order.request_context.get("suggested_items")
    suggested_lines = {(row["catalog_item_id"], row["evidence_message_id"]) for row in (suggestions or [])}
    result = []
    subtotal = Decimal("0.00")
    for index, row in enumerate(submitted):
        if not isinstance(row, dict):
            raise ValidationError({"items": f"Item {index + 1} inválido."})
        try:
            item_id = uuid.UUID(str(row.get("catalog_item_id")))
        except (TypeError, ValueError):
            raise ValidationError({"items": f"Associe o item {index + 1} ao catálogo."}) from None
        item = CatalogItem.objects.filter(pk=item_id, company=order.company, business_unit_id=unit_id, is_active=True).first()
        if not item:
            raise ValidationError({"items": f"Item {index + 1} não está ativo nesta unidade."})
        quantity = parse_quantity(row.get("quantity"))
        catalog_price = item.promotional_price or item.sale_price
        price_input = row.get("unit_price")
        if price_input in (None, ""):
            price_input = catalog_price
        price = decimal_value(price_input, "unit_price")
        discount = decimal_value(row.get("discount_amount", "0"), "discount_amount")
        surcharge = decimal_value(row.get("surcharge_amount", "0"), "surcharge_amount")
        base = (quantity * price).quantize(Decimal("0.01"))
        if discount > base:
            raise ValidationError({"discount_amount": "Desconto do item excede o valor bruto."})
        line_total = base - discount + surcharge
        if line_total > Decimal("9999999999.99"):
            raise ValidationError({"items": "Total do item excede o limite."})
        evidence_id = row.get("evidence_message_id")
        evidence = ""
        if evidence_id is not None:
            message = Message.objects.filter(pk=evidence_id, company=order.company, conversation=order.conversation, direction=Message.Direction.INBOUND).first()
            if not message:
                raise ValidationError({"evidence_message_id": "Mensagem não pertence à conversa."})
            evidence = str(row.get("evidence_text") or "")[:1000]
            if not evidence or evidence not in message.text:
                raise ValidationError({"evidence_text": "A evidência deve ser um trecho literal da mensagem recebida."})
        elif row.get("source") == "ai":
            raise ValidationError({"evidence_message_id": "Sugestão da IA precisa de evidência real."})
        if row.get("reviewed") is not True:
            raise ValidationError({"items": f"Confira o item {index + 1} antes de salvar."})
        from_ai = (str(item.pk), evidence_id) in suggested_lines if suggestions is not None else bool(evidence_id)
        result.append({
            "catalog_item_id": str(item.pk), "kind": item.kind, "name": item.name,
            "description": item.description[:1000], "unit": item.unit,
            "quantity": str(quantity), "unit_price": str(price),
            "discount_amount": str(discount), "surcharge_amount": str(surcharge),
            "line_total": str(line_total), "evidence_message_id": evidence_id,
            "evidence_text": evidence, "source": "ai" if from_ai else "human",
            "reviewed": True,
        })
        subtotal += line_total
    return result, subtotal


def validate_approved_lines(order):
    lines, subtotal = prepare_lines(order, order.items)
    if lines != order.items or subtotal != order.subtotal:
        raise ValidationError({"items": "Revise os itens e valores novamente antes de aprovar."})
    return subtotal
