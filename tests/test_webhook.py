import hashlib, hmac, json
from unittest.mock import patch
import pytest
from django.urls import reverse
from saas.models import Conversation, Message, Order

pytestmark = pytest.mark.django_db

def signature(secret, body): return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
def payload():
    return {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "meta-test-id"}, "contacts": [{"wa_id": "5511777777777", "profile": {"name": "Maria"}}], "messages": [{"id": "wamid.123", "from": "5511777777777", "type": "text", "text": {"body": "Olá"}}]}}]}]}

def test_webhook_verification(client, settings):
    settings.WHATSAPP_VERIFY_TOKEN = "verify-me"
    response = client.get(reverse("whatsapp-webhook"), {"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "42"})
    assert response.status_code == 200 and response.content == b"42"

def test_webhook_rejects_bad_signature(client, settings):
    settings.WHATSAPP_APP_SECRET = "secret"
    assert client.post(reverse("whatsapp-webhook"), data=b"{}", content_type="application/json", HTTP_X_HUB_SIGNATURE_256="bad").status_code == 403


def test_failed_status_preserves_proposal_on_automatic_reply(client, settings, tenant_data):
    settings.WHATSAPP_APP_SECRET = "secret"
    original = Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.order-intent", direction=Message.Direction.INBOUND,
    )
    prompt = Message.objects.create(
        company=original.company, conversation=original.conversation,
        external_id="wamid.order-question", direction=Message.Direction.OUTBOUND,
        response_to=original, status=Message.Status.SENT,
        raw_payload={"order_proposal": {"source_message_id": original.pk}},
    )
    data = payload()
    value = data["entry"][0]["changes"][0]["value"]
    value.pop("messages")
    value["statuses"] = [{"id": prompt.external_id, "status": Message.Status.FAILED}]
    body = json.dumps(data).encode()
    response = client.post(
        reverse("whatsapp-webhook"), data=body, content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
    )
    assert response.status_code == 200
    prompt.refresh_from_db()
    assert prompt.status == Message.Status.FAILED
    assert prompt.raw_payload["order_proposal"]["source_message_id"] == original.pk


@patch("saas.webhooks.analyze_conversation.delay")
@patch("saas.webhooks.answer_inbound_message.delay")
def test_webhook_is_idempotent(delay, analyze, client, settings, tenant_data, django_capture_on_commit_callbacks):
    settings.WHATSAPP_APP_SECRET = "secret"
    body = json.dumps(payload()).encode()
    headers = {"HTTP_X_HUB_SIGNATURE_256": signature("secret", body)}
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(reverse("whatsapp-webhook"), data=body, content_type="application/json", **headers).status_code == 200
        assert client.post(reverse("whatsapp-webhook"), data=body, content_type="application/json", **headers).status_code == 200
    assert Message.objects.filter(external_id="wamid.123").count() == 1
    delay.assert_called_once()
    analyze.assert_called_once()


@patch("saas.webhooks.store_inbound_attachment.delay")
@patch("saas.webhooks.analyze_conversation.delay")
@patch("saas.webhooks.answer_inbound_message.delay")
def test_webhook_queues_audio_without_early_analysis(delay, analyze, attachment, client, settings, tenant_data, django_capture_on_commit_callbacks):
    settings.WHATSAPP_APP_SECRET = "secret"
    data = payload()
    item = data["entry"][0]["changes"][0]["value"]["messages"][0]
    item.update(id="wamid.audio", type="audio", audio={"id": "meta-audio", "mime_type": "audio/ogg"})
    item.pop("text")
    body = json.dumps(data).encode()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("whatsapp-webhook"), data=body, content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
        )
    assert response.status_code == 200
    message = Message.objects.get(external_id="wamid.audio")
    assert message.ai_status == Message.AIStatus.QUEUED
    assert message.source_media_id == "meta-audio"
    delay.assert_called_once_with(message.pk)
    attachment.assert_called_once_with(message.pk)
    analyze.assert_not_called()


@patch("saas.webhooks.store_inbound_attachment.delay")
@patch("saas.webhooks.analyze_conversation.delay")
@patch("saas.webhooks.answer_inbound_message.delay")
def test_webhook_queues_received_document_with_caption(delay, analyze, attachment, client, settings, tenant_data, django_capture_on_commit_callbacks):
    settings.WHATSAPP_APP_SECRET = "secret"
    data = payload()
    item = data["entry"][0]["changes"][0]["value"]["messages"][0]
    item.update(
        id="wamid.receipt",
        type="document",
        document={
            "id": "meta-receipt",
            "mime_type": "application/pdf",
            "filename": "comprovante.pdf",
            "caption": "Comprovante PIX",
        },
    )
    item.pop("text")
    body = json.dumps(data).encode()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("whatsapp-webhook"), data=body, content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
        )

    assert response.status_code == 200
    message = Message.objects.get(external_id="wamid.receipt")
    assert message.ai_status == Message.AIStatus.QUEUED
    assert message.source_media_id == "meta-receipt"
    assert message.text == "Comprovante PIX"
    delay.assert_called_once_with(message.pk)
    attachment.assert_called_once_with(message.pk)
    analyze.assert_not_called()


@patch("saas.webhooks.analyze_conversation.delay")
@patch("saas.webhooks.answer_inbound_message.delay")
def test_new_message_reopens_closed_conversation_without_clearing_human_pause(
    answer, analyze, client, settings, tenant_data, django_capture_on_commit_callbacks,
):
    settings.WHATSAPP_APP_SECRET = "secret"
    conversation = tenant_data["conversation"]
    conversation.status = Conversation.Status.CLOSED
    conversation.ai_paused = True
    conversation.save(update_fields=("status", "ai_paused"))
    data = payload()
    data["entry"][0]["changes"][0]["value"]["messages"][0].update(
        id="wamid.return", **{"from": tenant_data["contact"].wa_id},
    )
    data["entry"][0]["changes"][0]["value"]["contacts"] = []
    body = json.dumps(data).encode()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("whatsapp-webhook"), data=body, content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
        )
    assert response.status_code == 200
    conversation.refresh_from_db()
    assert conversation.status == Conversation.Status.OPEN
    assert conversation.ai_paused is True
    client.force_login(tenant_data["user"])
    listed = client.get(reverse("api-conversations", args=[tenant_data["company"].pk]), {"status": ""})
    assert conversation.pk in [item["id"] for item in listed.json()["results"]]


@patch("saas.webhooks.analyze_conversation.delay")
@patch("saas.webhooks.answer_inbound_message.delay")
def test_webhook_without_profile_preserves_edited_contact_name(
    answer, analyze, client, settings, tenant_data, django_capture_on_commit_callbacks,
):
    settings.WHATSAPP_APP_SECRET = "secret"
    contact = tenant_data["contact"]
    contact.name = "Nome escolhido pela equipe"
    contact.save(update_fields=("name",))
    data = payload()
    data["entry"][0]["changes"][0]["value"]["contacts"] = []
    data["entry"][0]["changes"][0]["value"]["messages"][0].update(
        id="wamid.no-profile", **{"from": contact.wa_id},
    )
    body = json.dumps(data).encode()
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            reverse("whatsapp-webhook"), data=body, content_type="application/json",
            HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
        )
    assert response.status_code == 200
    contact.refresh_from_db()
    assert contact.name == "Nome escolhido pela equipe"


def test_delivery_failure_updates_order_notice_without_erasing_metadata(client, settings, tenant_data):
    settings.WHATSAPP_APP_SECRET = "secret"
    conversation = tenant_data["conversation"]
    order = Order.objects.create(
        company=tenant_data["company"], conversation=conversation,
        status=Order.Status.APPROVED, customer_notice_status=Order.CustomerNoticeStatus.SENT,
    )
    message = Message.objects.create(
        company=tenant_data["company"], conversation=conversation,
        external_id="wamid.order-notice", direction=Message.Direction.OUTBOUND,
        status=Message.Status.SENT, message_type="text", text="Pedido aprovado",
        idempotency_key=f"order-decision:{order.pk}", raw_payload={"template_name": "keep"},
    )
    data = {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "meta-test-id"},
        "statuses": [{"id": message.external_id, "status": "failed", "errors": [{"code": 131026}]}],
    }}]}]}
    body = json.dumps(data).encode()
    response = client.post(
        reverse("whatsapp-webhook"), data=body, content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256=signature("secret", body),
    )
    assert response.status_code == 200
    order.refresh_from_db()
    message.refresh_from_db()
    assert order.customer_notice_status == Order.CustomerNoticeStatus.FAILED
    assert message.status == Message.Status.FAILED
    assert message.raw_payload["template_name"] == "keep"
