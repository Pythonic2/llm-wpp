from datetime import timedelta
from unittest.mock import Mock, patch
from django.utils import timezone

import pytest

from saas.models import Conversation, Message, Order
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
