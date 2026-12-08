import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from saas.models import Conversation, ConversationReadState, Membership, Message, Order


pytestmark = pytest.mark.django_db


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _message(conversation, suffix, *, direction=Message.Direction.INBOUND):
    return Message.objects.create(
        company=conversation.company, conversation=conversation,
        external_id=f"wamid.notifications.{suffix}", direction=direction,
        message_type="text", text="Mensagem de teste",
    )


def test_notification_counts_and_read_cursor_are_per_user(tenant_data):
    company = tenant_data["company"]
    conversation = tenant_data["conversation"]
    before_human = _message(conversation, "before")
    conversation.ai_paused = True
    conversation.ai_paused_at = timezone.now()
    conversation.save(update_fields=["ai_paused", "ai_paused_at"])
    first = _message(conversation, "first")
    second = _message(conversation, "second")
    outgoing = _message(conversation, "outgoing", direction=Message.Direction.OUTBOUND)
    other_user = get_user_model().objects.create_user("second-operator", password="test")
    Membership.objects.create(company=company, user=other_user, role=Membership.Role.AGENT)
    pending = Order.objects.create(company=company, conversation=conversation)
    Order.objects.create(company=company, conversation=conversation, status=Order.Status.APPROVED)

    client = _client(tenant_data["user"])
    summary_url = reverse("api-company-notifications", args=[company.pk])
    read_url = reverse("api-conversation-read", args=[company.pk, conversation.pk])
    assert APIClient().get(summary_url).status_code in {401, 403}
    summary = client.get(summary_url)
    assert summary.status_code == 200
    assert summary.data["pending_orders"] == 1
    assert summary.data["latest_pending_order"]["id"] == str(pending.pk)
    assert summary.data["unread_messages"] == 2
    assert summary.data["unread_conversations"] == 1
    listed = client.get(reverse("api-conversations", args=[company.pk]))
    assert listed.data["results"][0]["unread_count"] == 2

    assert client.post(read_url, {"message_id": first.pk}, format="json").status_code == 200
    assert client.get(summary_url).data["unread_messages"] == 1
    assert client.post(read_url, {"message_id": before_human.pk}, format="json").status_code == 400
    assert client.post(read_url, {"message_id": outgoing.pk}, format="json").status_code == 404
    assert client.post(read_url, {"message_id": True}, format="json").status_code == 400
    assert client.post(read_url, {"message_id": second.pk}, format="json").status_code == 200
    assert client.post(read_url, {"message_id": first.pk}, format="json").status_code == 200
    assert ConversationReadState.objects.get(conversation=conversation, user=tenant_data["user"]).last_read_message_id == second.pk
    assert client.get(summary_url).data["unread_messages"] == 0
    assert _client(other_user).get(summary_url).data["unread_messages"] == 2

    _message(conversation, "new")
    assert client.get(summary_url).data["unread_messages"] == 1
    pending.status = Order.Status.REJECTED
    pending.save(update_fields=["status"])
    assert client.get(summary_url).data["pending_orders"] == 0


def test_notifications_are_tenant_scoped_and_ignore_ai_conversations(tenant_data):
    company = tenant_data["company"]
    other = tenant_data["company_b"]
    other_conversation = Conversation.objects.create(
        company=other, whatsapp_number=tenant_data["number_b"], contact=tenant_data["contact_b"],
        ai_paused=True, ai_paused_at=timezone.now(),
    )
    foreign_message = _message(other_conversation, "foreign")
    Order.objects.create(company=other, conversation=other_conversation)
    own_message = _message(tenant_data["conversation"], "ai-active")
    client = _client(tenant_data["user"])
    summary = client.get(reverse("api-company-notifications", args=[company.pk]))
    assert summary.data["pending_orders"] == 0
    assert summary.data["unread_messages"] == 0
    read_url = reverse("api-conversation-read", args=[company.pk, tenant_data["conversation"].pk])
    assert client.post(read_url, {"message_id": own_message.pk}, format="json").status_code == 400
    tenant_data["conversation"].ai_paused = True
    tenant_data["conversation"].ai_paused_at = timezone.now()
    tenant_data["conversation"].save(update_fields=["ai_paused", "ai_paused_at"])
    assert client.post(read_url, {"message_id": foreign_message.pk}, format="json").status_code == 404
    assert client.get(reverse("api-company-notifications", args=[other.pk])).status_code == 404
    assert client.post(reverse("api-conversation-read", args=[other.pk, other_conversation.pk]), {"message_id": foreign_message.pk}, format="json").status_code == 404
