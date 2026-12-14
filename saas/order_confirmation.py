"""Build and consume order proposals within the WhatsApp AI response flow."""

import re
import unicodedata
from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import BusinessUnit, CatalogItem, Message, Order
from .order_review import parse_quantity
from .services import suggest_order_lines

PROPOSAL_KEY = "order_proposal"
CONFIRMATION_WINDOW = timedelta(hours=24)
REQUEST = re.compile(
    r"^(?:(?:oi|ola|bom dia|boa tarde|boa noite) )?"
    r"(?:eu )?(?:quero|gostaria de|preciso de|vou (?:comprar|pedir|contratar)|"
    r"vamos (?:pedir|fechar|comprar|contratar)|"
    r"(?:pode|podem) (?:separar|reservar|encomendar|agendar|fazer|registrar)|"
    r"(?:faca|anote|separe|registre) (?:o |um |meu )?pedido)\b"
)
WITHDRAWAL = re.compile(r"\b(?:nao quero|nao vou|nao posso|desisti|cancela(?:r)?|deixa pra la)\b")
INQUIRY = re.compile(
    r"\b(?:quero|gostaria de|preciso de) (?:(?:saber|ver|cotar|consultar|informacoes|detalhes)\b"
    r"|(?:um |uma )?(?:orcamento|cotacao|preco|valor)\b)"
)
CORRECTION = re.compile(
    r"^(?:na verdade|corrigindo|troca|troque|prefiro|em vez de|sim mas)\b"
    r"|^(?:(?:sao|seriam|somente|apenas) )?\d+ (?:unidade(?:s)?|peca(?:s)?)\b"
)
AFFIRMATIVE = re.compile(
    r"(?:sim(?: obrigado| obrigada)?|confirmo|sim confirmo|"
    r"(?:sim )?(?:pode(?:m)?|podemos) (?:sim|seguir|prosseguir|encaminhar|fazer)"
    r"(?: (?:com )?(?:o|meu|esse|este) pedido)?|"
    r"(?:sim )?quero seguir(?: com (?:o|meu) pedido)?)"
)
SENT_STATUSES = (Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ)
ORDER_MESSAGE_TYPES = ("text", "audio")
MAX_CONTEXT_MESSAGES = 8
MAX_ITEMS = 10


def _normalized(text):
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in decomposed if not unicodedata.combining(c))))


def _catalog_terms(text):
    return " ".join(word[:-1] if len(word) > 3 and word.endswith("s") else word for word in _normalized(text).split())


def _messages(conversation):
    return Message.objects.filter(company_id=conversation.company_id, conversation=conversation)


def _event_time(message):
    return message.sent_at or message.created_at


def _snapshot(message):
    return {"message_id": message.pk, "text": message.text[:1000]}


def _active_unit(conversation, *, lock=False):
    units = BusinessUnit.objects.filter(company_id=conversation.company_id, is_active=True)
    if lock:
        units = units.select_for_update()
    scope = {"pk": conversation.business_unit_id} if conversation.business_unit_id else {"is_default": True}
    return units.filter(**scope).first()


def _order_source_available(conversation, source):
    latest = Order.objects.filter(company_id=conversation.company_id, conversation=conversation)
    if latest.filter(status=Order.Status.PENDING).exists():
        return False
    last = latest.order_by("-created_at", "-pk").first()
    return not last or (
        last.decided_at is not None and _event_time(source) > last.decided_at
        and (last.source_message_id is None or source.pk > last.source_message_id)
    )


def _catalog_candidates(conversation, unit, messages):
    names = {}
    for item in CatalogItem.objects.filter(company_id=conversation.company_id, business_unit=unit, is_active=True).iterator():
        names.setdefault(_catalog_terms(item.name), []).append(item)
    candidates = {}
    for message in messages:
        text = f" {_catalog_terms(message.text[:1000])} "
        exact = [name for name in names if name and f" {name} " in text]
        matches = [name for name in exact if not any(f" {name} " in f" {other} " for other in exact if name != other)]
        if not exact:
            tokens = set(text.split())
            partial = [name for name in names if len(name.split()) > 1 and len(tokens.intersection(name.split())) >= 2]
            if len(partial) == 1:
                matches = partial
        for name in matches:
            if len(names[name]) != 1:
                continue
            item = names[name][0]
            _, evidence = candidates.setdefault(str(item.pk), (item, {}))
            evidence[message.pk] = message
    return candidates


def prepare_order_proposal(incoming):
    """Ask the model to associate explicitly requested items with local evidence."""
    conversation = incoming.conversation
    current = _normalized(incoming.text)
    now = timezone.now()
    if not current or WITHDRAWAL.search(current) or INQUIRY.search(current) or AFFIRMATIVE.fullmatch(current):
        return None
    if not now - CONFIRMATION_WINDOW <= _event_time(incoming) <= now:
        return None
    messages = _messages(conversation)
    previous_offer = messages.filter(
        direction=Message.Direction.OUTBOUND, response_to__isnull=False, pk__lt=incoming.pk,
        created_at__gte=now - CONFIRMATION_WINDOW, raw_payload__has_key=PROPOSAL_KEY,
    ).order_by("-pk").first()
    correction = bool(previous_offer and CORRECTION.match(current))
    if previous_offer and not (REQUEST.match(current) or correction):
        return None

    history = []
    source = None
    latest = list(messages.filter(
        direction=Message.Direction.INBOUND, message_type__in=ORDER_MESSAGE_TYPES,
        pk__lte=incoming.pk, created_at__gte=now - CONFIRMATION_WINDOW,
    ).exclude(text="").order_by("-pk")[:MAX_CONTEXT_MESSAGES])
    for message in latest:
        if _event_time(message) < now - CONFIRMATION_WINDOW or _event_time(message) > _event_time(incoming):
            break
        normalized = _normalized(message.text)
        if WITHDRAWAL.search(normalized):
            break
        history.append(message)
        if REQUEST.match(normalized) and not INQUIRY.search(normalized):
            source = message
            break
    if source is None or not _order_source_available(conversation, source):
        return None
    if previous_offer and source.pk <= previous_offer.response_to_id and not correction:
        return None

    unit = _active_unit(conversation)
    if unit is None:
        return None
    candidates = _catalog_candidates(conversation, unit, history)
    if not candidates and source.pk == incoming.pk and len(latest) > 1:
        previous = latest[1]
        if (
            now - CONFIRMATION_WINDOW <= _event_time(previous) <= _event_time(source)
            and (previous_offer is None or previous.pk > previous_offer.pk)
            and not WITHDRAWAL.search(_normalized(previous.text))
            and _order_source_available(conversation, previous)
        ):
            candidates = _catalog_candidates(conversation, unit, [previous])
            if candidates:
                history.append(previous)
    if not 1 <= len(candidates) <= 30:
        return None
    context = [_snapshot(message) for message in reversed(history)]
    proposed = suggest_order_lines(conversation.company_id, context, [
        {"id": item_id, "name": item.name, "kind": item.kind, "evidence_ids": list(evidence)}
        for item_id, (item, evidence) in candidates.items()
    ])
    if not isinstance(proposed, list) or not 1 <= len(proposed) <= MAX_ITEMS:
        return None
    seen = set()
    items = []
    for row in proposed:
        if not isinstance(row, dict) or type(row.get("evidence_message_id")) is not int:
            return None
        item_id = row.get("catalog_item_id")
        if not isinstance(item_id, str) or item_id not in candidates or item_id in seen:
            return None
        item, evidence = candidates[item_id]
        message = evidence.get(row["evidence_message_id"])
        if message is None:
            return None
        try:
            raw_quantity = str(row.get("quantity") or "")
            quantity = format(parse_quantity(raw_quantity), "f") if raw_quantity else ""
        except ValidationError:
            return None
        seen.add(item_id)
        items.append({
            "catalog_item_id": item_id, "name": item.name, "kind": item.kind, "quantity": quantity,
            "unit_price": None, "reviewed": False, "source": "ai",
            "evidence_message_id": message.pk, "evidence_text": message.text[:1000],
        })
    if not correction and source.pk != incoming.pk and not any(item["evidence_message_id"] == incoming.pk for item in items):
        return None
    return {"unit_id": str(unit.pk), "source_message_id": source.pk, "messages": context, "items": items}


def proposal_question(proposal):
    items = ", ".join(f"{item['quantity']} × {item['name']}" if item["quantity"] else item["name"] for item in proposal["items"])
    return f"Podemos seguir com seu pedido de {items}? A equipe vai conferir os itens e as condições."


def confirmation_question(incoming, *, lock=False):
    if "?" in incoming.text or not AFFIRMATIVE.fullmatch(_normalized(incoming.text)):
        return None
    messages = _messages(incoming.conversation)
    earlier = messages.filter(pk__lt=incoming.pk).order_by("-pk")
    question = (earlier.select_for_update() if lock else earlier).first()
    if (
        question is None or question.direction != Message.Direction.OUTBOUND
        or question.response_to_id is None or question.status not in SENT_STATUSES
        or PROPOSAL_KEY not in question.raw_payload or question.sent_at is None
        or incoming.created_at < question.sent_at
        or not question.sent_at.replace(microsecond=0) <= _event_time(incoming) <= timezone.now()
        or timezone.now() >= question.sent_at + CONFIRMATION_WINDOW
    ):
        return None
    context = incoming.raw_payload.get("context")
    if isinstance(context, dict) and context.get("id") and context["id"] != question.external_id:
        return None
    follow_ups = messages.filter(
        direction=Message.Direction.INBOUND, pk__gt=incoming.pk,
    ).order_by("pk").values_list("text", flat=True)[:MAX_CONTEXT_MESSAGES]
    for text in follow_ups:
        normalized = _normalized(text)
        if WITHDRAWAL.search(normalized) or CORRECTION.match(normalized):
            return None
    return question


def create_confirmed_order(incoming, question_id):
    """Run while holding the conversation lock, before reserving the AI reply."""
    conversation = incoming.conversation
    question = confirmation_question(incoming, lock=True)
    if question is None or question.pk != question_id:
        return None
    proposal = question.raw_payload[PROPOSAL_KEY]
    source = _messages(conversation).filter(
        pk=proposal["source_message_id"], direction=Message.Direction.INBOUND, message_type__in=ORDER_MESSAGE_TYPES,
    ).first()
    if source is None or not _order_source_available(conversation, source):
        return None
    unit = _active_unit(conversation, lock=True)
    if unit is None or str(unit.pk) != proposal["unit_id"]:
        return None
    items = proposal["items"]
    current = {
        str(item.pk): (item.name, item.kind)
        for item in CatalogItem.objects.select_for_update().filter(
            pk__in=[row["catalog_item_id"] for row in items],
            company_id=conversation.company_id, business_unit=unit, is_active=True,
        ).order_by("pk")
    }
    if any(current.get(row["catalog_item_id"]) != (row["name"], row["kind"]) for row in items):
        return None
    order, created = Order.objects.get_or_create(
        company_id=conversation.company_id, conversation=conversation, source_message=source,
        defaults={
            "business_unit": unit, "items": items,
            "request_context": {
                "messages": proposal["messages"],
                "question": {"message_id": question.pk, "text": question.text},
                "reply": _snapshot(incoming),
                "suggested_items": [
                    {key: row[key] for key in ("catalog_item_id", "name", "kind", "quantity", "evidence_message_id")}
                    for row in items
                ],
            },
        },
    )
    return order if created else None
