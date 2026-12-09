from datetime import timedelta
from unittest.mock import Mock, patch
from django.utils import timezone

import pytest

from saas.models import BusinessUnit, CatalogItem, Conversation, Message, Order
from saas.tasks import analyze_conversation, answer_inbound_message, notify_hot_lead, notify_pending_order
from saas.tasks import is_explicit_payment_receipt


pytestmark = pytest.mark.django_db


def inbound(tenant_data, external_id="wamid.in", text="Olá"):
    return Message.objects.create(
        company=tenant_data["company"],
        conversation=tenant_data["conversation"],
        external_id=external_id,
        direction=Message.Direction.INBOUND,
        message_type="text",
        text=text,
        ai_status=Message.AIStatus.QUEUED,
    )


def catalog_item(tenant_data, name, **kwargs):
    company = kwargs.pop("company", tenant_data["company"])
    unit = kwargs.pop("business_unit", company.business_units.get(is_default=True))
    kind = kwargs.pop("kind", CatalogItem.Kind.PRODUCT)
    return CatalogItem.objects.create(
        company=company, business_unit=unit, name=name,
        kind=kind, **kwargs,
    )


def redis_with_lock():
    lock = Mock()
    lock.acquire.return_value = True
    client = Mock()
    client.lock.return_value = lock
    return client


@patch("saas.tasks.send_whatsapp_text", return_value="wamid.out")
@patch("saas.tasks.answer_with_rag", return_value="Resposta")
@patch("saas.tasks.conversation_ai_lock")
def test_ai_response_is_idempotent(lock_factory, answer, send, tenant_data):
    lock_factory.return_value = redis_with_lock().lock.return_value
    message = inbound(tenant_data)

    answer_inbound_message.run(message.pk)
    answer_inbound_message.run(message.pk)

    message.refresh_from_db()
    assert message.ai_status == Message.AIStatus.COMPLETED
    assert Message.objects.filter(response_to=message).count() == 1
    answer.assert_called_once()
    send.assert_called_once()


@patch("saas.tasks.answer_with_rag")
@patch("saas.tasks.conversation_ai_lock")
def test_human_takeover_skips_ai(lock_factory, answer, tenant_data):
    lock_factory.return_value = redis_with_lock().lock.return_value
    tenant_data["conversation"].ai_paused = True
    tenant_data["conversation"].save(update_fields=["ai_paused"])
    message = inbound(tenant_data)

    answer_inbound_message.run(message.pk)

    message.refresh_from_db()
    assert message.ai_status == Message.AIStatus.SKIPPED
    answer.assert_not_called()


@pytest.mark.parametrize("caption,filename,expected", [
    ("Quero saber se este modelo serve", "produto.jpg", False),
    ("", "catalogo.pdf", False),
    ("Comprovante PIX", "arquivo.pdf", True),
    ("", "recibo_pagamento.pdf", True),
])
def test_only_explicit_receipts_are_routed_as_payment(caption, filename, expected, tenant_data):
    message = Message(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        direction=Message.Direction.INBOUND, message_type="document", text=caption,
        raw_payload={"document": {"filename": filename}},
    )
    assert is_explicit_payment_receipt(message) is expected


@patch("saas.tasks.analyze_sales_conversation")
def test_sales_analysis_updates_follow_up(analysis, tenant_data):
    tenant_data["conversation"].last_message_at = timezone.now()
    tenant_data["conversation"].save(update_fields=["last_message_at"])
    analysis.return_value = {
        "temperature": "hot",
        "score": 91,
        "summary": "Cliente pediu proposta para contratar.",
        "buying_signals": ["Pediu uma proposta"],
        "objections": ["Prazo de implantação"],
        "recommended_action": "Enviar proposta e confirmar prazo.",
    }

    analyze_conversation.run(tenant_data["conversation"].pk)

    tenant_data["conversation"].refresh_from_db()
    assert tenant_data["conversation"].lead_temperature == Conversation.LeadTemperature.HOT
    assert tenant_data["conversation"].purchase_intent_score == 91
    assert tenant_data["conversation"].next_follow_up_at is not None


@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_order_analysis_deduplicates_by_request_message_after_rejection(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks,
):
    catalog_item(tenant_data, "Leite")
    first = inbound(tenant_data, "wamid.order.first", "Quero comprar um leite")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Cliente fez um pedido.",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar pedido.",
        "order_requested": True, "order_source_message_id": first.pk,
        "order": {"items": [{"name": "Leite", "quantity": "1"}], "summary": "Um leite"},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    order = Order.objects.get(conversation=tenant_data["conversation"])
    order.status = Order.Status.REJECTED
    order.decided_at = timezone.now()
    order.save(update_fields=["status", "decided_at"])

    inbound(tenant_data, "wamid.order.followup")
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 1
    assert notify.call_count == 1

    second = inbound(tenant_data, "wamid.order.second", "Quero pedir mais um leite")
    analysis.return_value["order_source_message_id"] = second.pk
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 2
    assert notify.call_count == 2


@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_product_purchase_is_consolidated_across_customer_messages(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks,
):
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Compra de chopeira",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    source = inbound(tenant_data, "wamid.chop.request", "Quero comprar uma chopeira")
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()

    inbound(tenant_data, "wamid.chop.variant", "Kit completo")
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    order = Order.objects.get(conversation=tenant_data["conversation"])
    assert order.source_message_id == source.pk
    assert order.items == []
    assert order.total is None
    assert "Kit completo" in order.notes
    notify.assert_called_once()

    inbound(tenant_data, "wamid.chop.payment", "Pix")
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.chop.logo", direction=Message.Direction.INBOUND,
        message_type="image", source_media_id="media-logo",
    )
    inbound(tenant_data, "wamid.chop.colors", "Vermelho e amarelo")
    analysis.return_value["summary"] = "Carrinho Completo, Pix e cores vermelho e amarelo"
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
        analyze_conversation.run(tenant_data["conversation"].pk)
    order.refresh_from_db()
    assert "Pix" in order.notes
    assert "Imagem recebida na conversa" in order.notes
    assert "Vermelho e amarelo" in order.notes
    assert "Carrinho Completo, Pix e cores vermelho e amarelo" in order.summary
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 1
    notify.assert_called_once()


@pytest.mark.parametrize("offer,expected", [
    ("Você gostaria que eu encaminhasse essa solicitação à equipe comercial?", True),
    ("Deseja saber mais sobre o produto?", False),
])
@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_short_yes_creates_order_only_after_commercial_handoff(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks, offer, expected,
):
    analysis.return_value = {
        "temperature": "hot", "score": 85, "summary": "Cliente escolheu chopeira",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar pedido",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    source = inbound(tenant_data, "wamid.handoff.request", "Quero comprar uma chopeira")
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.handoff.offer", direction=Message.Direction.OUTBOUND,
        message_type="text", text=offer,
    )
    inbound(tenant_data, "wamid.handoff.yes", "Sim")
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    orders = Order.objects.filter(conversation=tenant_data["conversation"])
    assert orders.exists() is expected
    if expected:
        order = orders.get()
        assert order.source_message_id == source.pk
        assert "Sim" in order.notes
        notify.assert_called_once()
    else:
        notify.assert_not_called()


@pytest.mark.parametrize("request_text", [
    "Quanto custa uma chopeira?", "Quero comprar", "Não quero comprar uma chopeira",
])
@patch("saas.tasks.analyze_sales_conversation")
def test_product_fallback_rejects_quotes_and_generic_requests(analysis, tenant_data, request_text):
    analysis.return_value = {
        "temperature": "warm", "score": 40, "summary": "Consulta",
        "buying_signals": [], "objections": [], "recommended_action": "Responder",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    inbound(tenant_data, "wamid.quote.product", request_text)
    inbound(tenant_data, "wamid.quote.followup", "Kit completo")
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.analyze_sales_conversation")
def test_product_fallback_respects_customer_withdrawal(analysis, tenant_data):
    analysis.return_value = {
        "temperature": "warm", "score": 40, "summary": "Cliente desistiu",
        "buying_signals": [], "objections": [], "recommended_action": "Encerrar",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    inbound(tenant_data, "wamid.withdraw.request", "Quero comprar uma chopeira")
    inbound(tenant_data, "wamid.withdraw.variant", "Kit completo")
    inbound(tenant_data, "wamid.withdraw.cancel", "Não quero comprar agora")
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.extract_hot_lead_details")
@patch("saas.tasks.send_whatsapp_text", return_value="wamid.alert")
def test_delivered_hot_lead_alert_is_not_repeated_for_new_details(send, details, tenant_data):
    company = tenant_data["company"]
    company.hot_lead_notifications_enabled = True
    company.hot_lead_notification_phone = "5511999990000"
    company.save(update_fields=["hot_lead_notifications_enabled", "hot_lead_notification_phone"])
    conversation = tenant_data["conversation"]
    conversation.lead_temperature = Conversation.LeadTemperature.HOT
    conversation.save(update_fields=["lead_temperature"])
    details.side_effect = [{"resumo": "Primeiro detalhe"}, {"resumo": "Novo detalhe"}]
    notify_hot_lead.run(conversation.pk)
    notify_hot_lead.run(conversation.pk)
    send.assert_called_once()
    details.assert_called_once()


@patch("saas.tasks.notify_hot_lead.apply_async")
@patch("saas.tasks.send_whatsapp_text", return_value="wamid.quiet.alert")
def test_hot_lead_alert_waits_for_conversation_to_settle(send, queue, tenant_data):
    company = tenant_data["company"]
    company.hot_lead_notifications_enabled = True
    company.hot_lead_notification_phone = "5511999990000"
    company.save(update_fields=["hot_lead_notifications_enabled", "hot_lead_notification_phone"])
    conversation = tenant_data["conversation"]
    conversation.lead_temperature = Conversation.LeadTemperature.HOT
    conversation.last_message_at = timezone.now()
    conversation.save(update_fields=["lead_temperature", "last_message_at"])

    notify_hot_lead.run(conversation.pk)
    queue.assert_called_once()
    send.assert_not_called()
    conversation.refresh_from_db()
    assert not conversation.hot_lead_notification_message_id

    conversation.last_message_at = timezone.now() - timedelta(minutes=2)
    conversation.save(update_fields=["last_message_at"])
    notify_hot_lead.run(conversation.pk)
    send.assert_called_once()
    conversation.refresh_from_db()
    assert conversation.hot_lead_notification_message_id == "wamid.quiet.alert"
    conversation.lead_temperature = Conversation.LeadTemperature.WARM
    conversation.save(update_fields=["lead_temperature"])
    notify_hot_lead.run(conversation.pk)
    send.assert_called_once()


@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_order_analysis_stops_while_approval_is_pending_and_requires_new_request(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks,
):
    catalog_item(tenant_data, "Soro")
    first = inbound(tenant_data, "wamid.order.initial", "Quero comprar um soro")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Pedido de soro",
        "buying_signals": [], "objections": [], "recommended_action": "Aprovar pedido",
        "order_requested": True, "order_source_message_id": first.pk,
        "order": {"items": [{"name": "Soro", "quantity": "1"}]},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    second = inbound(tenant_data, "wamid.order.repeat", "Pode fazer o pedido de soro")
    analysis.return_value["order_source_message_id"] = second.pk
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 1
    assert notify.call_count == 1

    order = Order.objects.get(conversation=tenant_data["conversation"])
    order.status = Order.Status.APPROVED
    order.decided_at = timezone.now()
    order.save(update_fields=["status", "decided_at"])
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 1

    third = inbound(tenant_data, "wamid.order.new", "Quero comprar outro soro")
    analysis.return_value["order_source_message_id"] = third.pk
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert Order.objects.filter(conversation=tenant_data["conversation"]).count() == 2
    assert notify.call_count == 2


@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_ai_order_requires_active_catalog_item_and_ignores_generated_price(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks,
):
    source = inbound(tenant_data, "wamid.catalog.request", "Quero contratar instalacao")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Serviço solicitado",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": True, "order_source_message_id": source.pk,
        "order": {"items": [{"name": "INSTALAÇÃO", "quantity": "1", "unit_price": "9999.00"}],
                  "total": "9999.00", "summary": "Instalação"},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    notify.assert_not_called()

    item = catalog_item(tenant_data, "Instalação", kind=CatalogItem.Kind.SERVICE)
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    order = Order.objects.get(conversation=tenant_data["conversation"])
    assert len(order.items) == 1
    assert order.items[0]["catalog_item_id"] == str(item.pk)
    assert order.items[0]["name"] == "Instalação"
    assert order.items[0]["quantity"] == "1"
    assert order.items[0]["unit_price"] is None
    assert order.items[0]["evidence_message_id"] == source.pk
    assert order.items[0]["evidence_text"] == source.text
    assert order.items[0]["reviewed"] is False
    assert order.total is None
    assert order.business_unit_id == item.business_unit_id
    notify.assert_called_once()


@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_direct_service_request_prepares_one_order_when_analysis_misses_it(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks,
):
    service = catalog_item(tenant_data, "Higienização de estofados", kind=CatalogItem.Kind.SERVICE)
    source = inbound(tenant_data, "wamid.service.request", "Quero uma higienização")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Interesse no serviço",
        "buying_signals": [], "objections": [], "recommended_action": "Confirmar escopo",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
        analyze_conversation.run(tenant_data["conversation"].pk)
    order = Order.objects.get(conversation=tenant_data["conversation"])
    assert order.status == Order.Status.PENDING
    assert order.source_message_id == source.pk
    assert order.items == []
    assert order.business_unit_id == service.business_unit_id
    assert order.total is None
    notify.assert_called_once()


@pytest.mark.parametrize("request_text,kind", [
    ("Quanto custa uma higienização?", CatalogItem.Kind.SERVICE),
    ("Não quero uma higienização", CatalogItem.Kind.SERVICE),
    ("Quero saber sobre higienização", CatalogItem.Kind.SERVICE),
    ("Meu vizinho disse quero uma higienização", CatalogItem.Kind.SERVICE),
    ("Quero uma higienização", CatalogItem.Kind.PRODUCT),
])
@patch("saas.tasks.analyze_sales_conversation")
def test_direct_service_request_rejects_quote_negation_and_products(
    analysis, tenant_data, request_text, kind,
):
    catalog_item(tenant_data, "Higienização de estofados", kind=kind)
    inbound(tenant_data, "wamid.service.no-order", request_text)
    analysis.return_value = {
        "temperature": "warm", "score": 55, "summary": "Interesse",
        "buying_signals": [], "objections": [], "recommended_action": "Responder",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.analyze_sales_conversation")
def test_ambiguous_service_request_waits_for_human_catalog_selection(analysis, tenant_data):
    catalog_item(tenant_data, "Higienização de estofados", kind=CatalogItem.Kind.SERVICE)
    catalog_item(tenant_data, "Higienização de colchões", kind=CatalogItem.Kind.SERVICE)
    source = inbound(tenant_data, "wamid.service.ambiguous", "Quero uma higienização")
    analysis.return_value = {
        "temperature": "hot", "score": 85, "summary": "Solicitação de serviço",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar item",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    order = Order.objects.get(conversation=tenant_data["conversation"])
    assert order.source_message_id == source.pk
    assert order.items == []
    assert order.status == Order.Status.PENDING


@pytest.mark.parametrize("unavailable", ["inactive", "other_unit"])
@patch("saas.tasks.analyze_sales_conversation")
def test_direct_service_request_requires_active_service_in_conversation_unit(
    analysis, tenant_data, unavailable,
):
    if unavailable == "inactive":
        catalog_item(tenant_data, "Higienização de estofados", kind=CatalogItem.Kind.SERVICE, is_active=False)
    else:
        other_unit = BusinessUnit.objects.create(company=tenant_data["company"], name="Outra", slug="outra")
        catalog_item(tenant_data, "Higienização de estofados", kind=CatalogItem.Kind.SERVICE, business_unit=other_unit)
    inbound(tenant_data, "wamid.service.unavailable", "Quero uma higienização")
    analysis.return_value = {
        "temperature": "hot", "score": 85, "summary": "Solicitação de serviço",
        "buying_signals": [], "objections": [], "recommended_action": "Verificar",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.analyze_sales_conversation")
def test_direct_service_request_ignores_old_imported_message(analysis, tenant_data):
    from datetime import timedelta

    catalog_item(tenant_data, "Higienização de estofados", kind=CatalogItem.Kind.SERVICE)
    source = inbound(tenant_data, "wamid.service.history", "Quero uma higienização")
    source.sent_at = timezone.now() - timedelta(days=2)
    source.save(update_fields=["sent_at"])
    analysis.return_value = {
        "temperature": "warm", "score": 50, "summary": "Histórico",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": False, "order_source_message_id": None, "order": {"items": []},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@pytest.mark.parametrize("catalog_case", ["unrelated", "wrong_source", "inactive", "other_company", "other_unit", "ambiguous"])
@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_ai_order_rejects_unmatched_or_unavailable_catalog_item(
    analysis, notify, tenant_data, catalog_case, django_capture_on_commit_callbacks,
):
    source_text = "Quero comprar soro" if catalog_case in {"unrelated", "wrong_source"} else "Quero comprar chopeira"
    source = inbound(tenant_data, f"wamid.catalog.{catalog_case}", source_text)
    proposed_name = "Soro" if catalog_case == "unrelated" else "Chopeira"
    if catalog_case == "other_company":
        catalog_item(tenant_data, "Chopeira", company=tenant_data["company_b"])
    elif catalog_case == "other_unit":
        other_unit = BusinessUnit.objects.create(company=tenant_data["company"], name="Outra", slug="outra")
        catalog_item(tenant_data, "Chopeira", business_unit=other_unit)
    elif catalog_case == "inactive":
        catalog_item(tenant_data, "Chopeira", is_active=False)
    elif catalog_case == "ambiguous":
        catalog_item(tenant_data, "Chopeira")
        catalog_item(tenant_data, "CHOPEIRA")
    else:
        catalog_item(tenant_data, "Chopeira")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Pedido sugerido",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": True, "order_source_message_id": source.pk,
        "order": {"items": [{"name": proposed_name, "quantity": "1"}]},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    notify.assert_not_called()


@pytest.mark.parametrize("names", [["Leite", "Soro"], ["Leite", "Leite"]])
@patch("saas.tasks.notify_pending_order.delay")
@patch("saas.tasks.analyze_sales_conversation")
def test_ai_order_rejects_mixed_or_duplicate_items(
    analysis, notify, tenant_data, names, django_capture_on_commit_callbacks,
):
    catalog_item(tenant_data, "Leite")
    source = inbound(tenant_data, "wamid.catalog.mixed", "Quero comprar leite e soro")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Pedido sugerido",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar",
        "order_requested": True, "order_source_message_id": source.pk,
        "order": {"items": [{"name": name, "quantity": "1"} for name in names]},
    }
    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    notify.assert_not_called()


@patch("saas.tasks.analyze_sales_conversation")
def test_ai_cannot_create_order_from_quote_or_vague_request(analysis, tenant_data):
    catalog_item(tenant_data, "Soro")
    source = inbound(tenant_data, "wamid.quote", "Qual o preço do soro?")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Cotação",
        "buying_signals": [], "objections": [], "recommended_action": "Responder",
        "order_requested": True, "order_source_message_id": source.pk,
        "order": {"items": [{"name": "Soro", "quantity": "1"}]},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    source.text = "Quero comprar"
    source.save(update_fields=["text"])
    analysis.return_value["order"]["items"] = []
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    analysis.return_value["order"]["items"] = [{"name": "Soro", "quantity": "1"}]
    source.text = "Não quero comprar soro agora"
    source.save(update_fields=["text"])
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()
    source.text = "Não quero contratar soro agora"
    source.save(update_fields=["text"])
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.send_whatsapp_text", return_value="wamid.pending-alert")
def test_order_alert_requires_opt_in_and_sends_only_once(send, tenant_data):
    company = tenant_data["company"]
    company.hot_lead_notification_phone = "+5511999999999"
    company.save(update_fields=["hot_lead_notification_phone"])
    order = Order.objects.create(company=company, conversation=tenant_data["conversation"])
    notify_pending_order.run(str(order.pk))
    send.assert_not_called()
    company.order_notifications_enabled = True
    company.save(update_fields=["order_notifications_enabled"])
    notify_pending_order.run(str(order.pk))
    notify_pending_order.run(str(order.pk))
    send.assert_called_once()


@patch("saas.tasks.analyze_sales_conversation")
def test_order_analysis_rejects_missing_or_cross_tenant_source(analysis, tenant_data):
    catalog_item(tenant_data, "Leite")
    analysis.return_value = {
        "temperature": "hot", "score": 90, "summary": "Cliente fez um pedido.",
        "buying_signals": [], "objections": [], "recommended_action": "Revisar pedido.",
        "order_requested": True, "order_source_message_id": None,
        "order": {"items": [{"name": "Leite", "quantity": "1"}]},
    }
    analyze_conversation.run(tenant_data["conversation"].pk)
    other_conversation = Conversation.objects.create(
        company=tenant_data["company_b"], whatsapp_number=tenant_data["number_b"],
        contact=tenant_data["contact_b"],
    )
    other_message = Message.objects.create(
        company=tenant_data["company_b"], conversation=other_conversation,
        external_id="wamid.other.order", direction=Message.Direction.INBOUND,
        message_type="text", text="Quero um leite",
    )
    analysis.return_value["order_source_message_id"] = other_message.pk
    analyze_conversation.run(tenant_data["conversation"].pk)
    assert not Order.objects.filter(conversation=tenant_data["conversation"]).exists()


@patch("saas.tasks.notify_hot_lead.apply_async")
@patch("saas.tasks.analyze_sales_conversation")
def test_hot_lead_notification_is_queued_until_delivery_is_confirmed(
    analysis, notify, tenant_data, django_capture_on_commit_callbacks
):
    tenant_data["company"].hot_lead_notifications_enabled = True
    tenant_data["company"].hot_lead_notification_phone = "+55 11 99999-0000"
    tenant_data["company"].save(
        update_fields=["hot_lead_notifications_enabled", "hot_lead_notification_phone"]
    )
    analysis.return_value = {
        "temperature": "hot",
        "score": 91,
        "summary": "Cliente pediu proposta para contratar.",
        "buying_signals": ["Pediu uma proposta"],
        "objections": [],
        "recommended_action": "Enviar proposta.",
    }

    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    tenant_data["conversation"].refresh_from_db()
    assert tenant_data["conversation"].hot_lead_notified_at is None
    notify.assert_called_once_with(args=[tenant_data["conversation"].pk], countdown=90)

    with django_capture_on_commit_callbacks(execute=True):
        analyze_conversation.run(tenant_data["conversation"].pk)
    tenant_data["conversation"].refresh_from_db()
    assert tenant_data["conversation"].hot_lead_notified_at is None
    assert notify.call_count == 1


@patch("saas.tasks.extract_hot_lead_details", return_value=None)
@patch("saas.tasks.send_whatsapp_text", return_value="wamid.alert")
def test_hot_lead_notification_contains_conversation_summary(send, details, tenant_data):
    company = tenant_data["company"]
    company.hot_lead_notifications_enabled = True
    company.hot_lead_notification_phone = "5511999990000"
    company.save(update_fields=["hot_lead_notifications_enabled", "hot_lead_notification_phone"])
    conversation = tenant_data["conversation"]
    conversation.lead_temperature = Conversation.LeadTemperature.HOT
    conversation.purchase_intent_score = 91
    conversation.analysis_summary = "Cliente quer receber uma proposta hoje."
    conversation.recommended_action = "Ligar e enviar a proposta."
    conversation.save(
        update_fields=[
            "lead_temperature", "purchase_intent_score", "analysis_summary", "recommended_action"
        ]
    )

    notify_hot_lead.run(conversation.pk)

    conversation.refresh_from_db()
    assert conversation.hot_lead_notified_at is not None
    assert conversation.hot_lead_notification_message_id == "wamid.alert"
    assert send.call_args.args[1] == "5511999990000"
    assert "Novo lead quente" in send.call_args.args[2]
    assert "Cliente quer receber uma proposta hoje." in send.call_args.args[2]
