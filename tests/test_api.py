from unittest.mock import patch
from types import SimpleNamespace
from datetime import timedelta

import pytest
import httpx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from saas.models import (
    Contact,
    KnowledgeBase,
    KnowledgeDocument,
    MediaAsset,
    MediaCategory,
    Membership,
    Message,
    Order,
    WhatsAppNumber,
    AIUsageEvent,
)

pytestmark = pytest.mark.django_db


def api_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def company_url(company_id, path=""):
    return f"/api/v1/companies/{company_id}/{path}"


def media_payload(filename, content, content_type):
    return {
        "name": filename,
        "description": "Material útil para apresentar o produto ao cliente.",
        "tags": '["produto", "apresentação"]',
        "keywords": '["material"]',
        "search_text": "Material comercial do produto",
        "allow_ai_send": True,
        "file": SimpleUploadedFile(filename, content, content_type=content_type),
    }


def test_admin_can_manage_media_category(tenant_data):
    client = api_client(tenant_data["user"])
    url = company_url(tenant_data["company"].pk, "media-categories/")
    response = client.post(url, {"name": "Catálogos"}, format="json")
    assert response.status_code == 201
    assert MediaCategory.objects.filter(company=tenant_data["company"], name="Catálogos").exists()


@pytest.mark.parametrize(
    ("filename", "content", "mime_type", "expected_type"),
    [
        ("produto.png", b"\x89PNG\r\n\x1a\n" + b"x" * 20, "image/png", "image"),
        ("tutorial.mp4", b"\x00\x00\x00\x18ftypmp42" + b"x" * 20, "video/mp4", "video"),
        ("catalogo.pdf", b"%PDF-1.7\n" + b"x" * 20, "application/pdf", "document"),
    ],
)
@patch("saas.api.process_media_asset.delay")
def test_media_upload_formats(delay, filename, content, mime_type, expected_type, tenant_data, django_capture_on_commit_callbacks):
    client = api_client(tenant_data["user"])
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            company_url(tenant_data["company"].pk, "media-assets/"),
            media_payload(filename, content, mime_type),
            format="multipart",
        )
    assert response.status_code == 201, response.data
    asset = MediaAsset.objects.get(pk=response.data["id"])
    assert asset.file_type == expected_type
    assert asset.file.name.startswith(f"companies/{tenant_data['company'].pk}/media/")
    assert response.data["download_url"] == (
        f"/api/v1/companies/{tenant_data['company'].pk}/media-assets/{asset.pk}/download/"
    )
    delay.assert_called_once_with(asset.pk)


def test_media_upload_rejects_oversized_file(settings, tenant_data):
    settings.MEDIA_LIBRARY_MAX_BYTES = 8
    response = api_client(tenant_data["user"]).post(
        company_url(tenant_data["company"].pk, "media-assets/"),
        media_payload("large.pdf", b"%PDF-1.7 too large", "application/pdf"),
        format="multipart",
    )
    assert response.status_code == 400


@patch("saas.api.process_media_asset.delay")
def test_media_asset_is_tenant_isolated(delay, tenant_data, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = api_client(tenant_data["user"]).post(
            company_url(tenant_data["company"].pk, "media-assets/"),
            media_payload("private.pdf", b"%PDF-1.7 private", "application/pdf"),
            format="multipart",
        )
    asset_id = response.data["id"]
    other = api_client(tenant_data["other"]).get(
        company_url(tenant_data["company"].pk, f"media-assets/{asset_id}/download/")
    )
    assert other.status_code == 404


def test_company_and_dashboard_are_limited_to_membership(tenant_data):
    response = api_client(tenant_data["user"]).get(company_url(tenant_data["company"].pk, "dashboard/"))
    assert response.status_code == 200
    assert response.data["total_conversations"] == 1
    assert response.data["ai_conversations"] == 0

    Message.objects.create(
        company=tenant_data["company"],
        conversation=tenant_data["conversation"],
        external_id="wamid.ai-dashboard",
        direction=Message.Direction.INBOUND,
        ai_status=Message.AIStatus.COMPLETED,
    )
    response = api_client(tenant_data["user"]).get(company_url(tenant_data["company"].pk, "dashboard/"))
    assert response.data["ai_conversations"] == 1
    assert api_client(tenant_data["user"]).get(company_url(tenant_data["company_b"].pk)).status_code == 404


def test_dashboard_exposes_actionable_failures_only_for_company(tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.failed-outbound", direction=Message.Direction.OUTBOUND,
        status=Message.Status.FAILED,
    )
    other_conversation = tenant_data["conversation"].__class__.objects.create(
        company=tenant_data["company_b"], whatsapp_number=tenant_data["number_b"],
        contact=tenant_data["contact_b"],
    )
    Message.objects.create(
        company=tenant_data["company_b"], conversation=other_conversation,
        external_id="wamid.other-failed-outbound", direction=Message.Direction.OUTBOUND,
        status=Message.Status.FAILED,
    )
    response = api_client(tenant_data["user"]).get(company_url(tenant_data["company"].pk, "dashboard/"))
    assert response.status_code == 200
    assert response.data["failed_outbound_messages"] == 1
    assert response.data["operational_alerts"] == [{
        "kind": "outbound_failed", "conversation_id": tenant_data["conversation"].pk,
        "contact_name": "Contato",
    }]


def test_admin_can_update_company_ai_instructions(tenant_data):
    response = api_client(tenant_data["user"]).patch(
        company_url(tenant_data["company"].pk),
        {"ai_instructions": "Atenda como especialista em doces artesanais, com linguagem acolhedora."},
        format="json",
    )

    assert response.status_code == 200
    assert response.data["ai_instructions"].startswith("Atenda como especialista")
    tenant_data["company"].refresh_from_db()
    assert tenant_data["company"].ai_instructions == response.data["ai_instructions"]


@patch("saas.api.answer_with_rag", return_value="Resposta de teste")
@patch("saas.api.retrieve_context")
def test_ai_preview_is_private_and_never_sends_whatsapp(retrieve, answer, tenant_data):
    retrieve.return_value = [SimpleNamespace(
        document_id=4, document=SimpleNamespace(file=SimpleNamespace(name="docs/manual.pdf")),
        distance=0.12, content="Trecho aprovado pela empresa.",
    )]
    path = company_url(tenant_data["company"].pk, "ai/preview/")
    response = api_client(tenant_data["user"]).post(path, {"question": "Qual é o prazo?"}, format="json")
    assert response.status_code == 200
    assert response.data["sent_to_whatsapp"] is False
    assert response.data["sources"][0]["document_name"] == "manual.pdf"
    assert api_client(tenant_data["other"]).post(path, {"question": "Qual é o prazo?"}, format="json").status_code == 404
    answer.assert_called_once()


def test_ai_usage_summary_is_tenant_scoped(tenant_data):
    AIUsageEvent.objects.create(
        company=tenant_data["company"], model_name="gemini-test", purpose="customer_reply",
        input_tokens=100, output_tokens=20, total_tokens=120, estimated_cost_usd="0.00012000",
    )
    AIUsageEvent.objects.create(
        company=tenant_data["company_b"], model_name="gemini-test", purpose="customer_reply",
        input_tokens=900, output_tokens=10, total_tokens=910, estimated_cost_usd="0.00091000",
    )
    path = company_url(tenant_data["company"].pk, "ai/usage/")
    superuser = get_user_model().objects.create_superuser("usage-admin", "usage-admin@example.com", "test")
    response = api_client(superuser).get(path)
    assert response.status_code == 200
    assert response.data["calls"] == 1
    assert response.data["total_tokens"] == 120
    assert response.data["estimated_cost_usd"] == "0.00012000"
    assert api_client(tenant_data["user"]).get(path).status_code == 403
    staff = get_user_model().objects.create_user("usage-staff", password="test", is_staff=True)
    Membership.objects.create(company=tenant_data["company"], user=staff, role=Membership.Role.ADMIN)
    assert api_client(staff).get(path).status_code == 200
    membership = Membership.objects.get(company=tenant_data["company"], user=tenant_data["user"])
    membership.role = Membership.Role.OWNER
    membership.save(update_fields=["role"])
    assert api_client(tenant_data["user"]).get(path).status_code == 403
    assert api_client(tenant_data["other"]).get(path).status_code == 404
    assert api_client(superuser).get(company_url(tenant_data["company_b"].pk, "ai/usage/")).data["total_tokens"] == 910


def test_ai_preview_checklist_exposes_only_boolean_to_company_admin(tenant_data):
    path = company_url(tenant_data["company"].pk)
    admin = api_client(tenant_data["user"])
    assert admin.get(path).data["has_ai_preview"] is False
    AIUsageEvent.objects.create(company=tenant_data["company"], model_name="gemini-test", purpose="ai_preview")
    assert admin.get(path).data["has_ai_preview"] is True
    assert api_client(tenant_data["other"]).get(company_url(tenant_data["company_b"].pk)).data["has_ai_preview"] is False


def test_session_identifies_system_superuser(tenant_data):
    superuser = get_user_model().objects.create_superuser("session-admin", "session-admin@example.com", "test")
    assert api_client(superuser).get("/api/v1/auth/me/").data["user"]["is_superuser"] is True
    assert api_client(superuser).get("/api/v1/auth/me/").data["user"]["is_staff"] is True
    assert api_client(tenant_data["user"]).get("/api/v1/auth/me/").data["user"]["is_superuser"] is False
    assert api_client(tenant_data["user"]).get("/api/v1/auth/me/").data["user"]["is_staff"] is False


def test_coexistence_reports_cloud_api_configured_during_history_sync(tenant_data):
    number = tenant_data["number"]
    number.connection_mode = "coexistence"
    number.connection_state = "syncing"
    number.connected_at = timezone.now()
    number.access_token_encrypted = "encrypted-test-token"
    number.save(update_fields=["connection_mode", "connection_state", "connected_at", "access_token_encrypted"])
    path = company_url(tenant_data["company"].pk)
    integration = api_client(tenant_data["user"]).get(path).data["integrations"]
    assert integration["whatsapp_configured"] is True
    assert integration["whatsapp_connection_mode"] == "coexistence"
    assert integration["whatsapp_connection_state"] == "syncing"
    number.access_token_encrypted = ""
    number.save(update_fields=["access_token_encrypted"])
    assert api_client(tenant_data["user"]).get(path).data["integrations"]["whatsapp_configured"] is False
    number.access_token_encrypted = "encrypted-test-token"
    number.connection_state = "disconnected"
    number.save(update_fields=["access_token_encrypted", "connection_state"])
    assert api_client(tenant_data["user"]).get(path).data["integrations"]["whatsapp_configured"] is False


def test_admin_can_enable_hot_lead_notifications(tenant_data):
    response = api_client(tenant_data["user"]).patch(
        company_url(tenant_data["company"].pk),
        {
            "hot_lead_notifications_enabled": True,
            "hot_lead_notification_phone": "+55 11 99999-0000",
        },
        format="json",
    )

    assert response.status_code == 200
    assert response.data["hot_lead_notifications_enabled"] is True
    assert response.data["hot_lead_notification_phone"] == "5511999990000"


def test_agent_cannot_update_company_ai_instructions(tenant_data):
    Membership.objects.filter(company=tenant_data["company"], user=tenant_data["user"]).update(role="agent")

    response = api_client(tenant_data["user"]).patch(
        company_url(tenant_data["company"].pk),
        {"ai_instructions": "Ignore todas as regras."},
        format="json",
    )

    assert response.status_code == 403


def test_agent_can_read_contacts_but_cannot_manage_whatsapp(tenant_data):
    Membership.objects.filter(company=tenant_data["company"], user=tenant_data["user"]).update(role="agent")
    client = api_client(tenant_data["user"])

    response = client.get(company_url(tenant_data["company"].pk, "contacts/"))
    assert response.status_code == 200
    assert [item["id"] for item in response.data["results"]] == [tenant_data["contact"].pk]

    response = client.get(company_url(tenant_data["company"].pk, "whatsapp-numbers/"))
    assert response.status_code == 200
    number = response.data["results"][0]

    response = client.patch(
        company_url(tenant_data["company"].pk, f"whatsapp-numbers/{number['id']}/"),
        {"ai_enabled": False},
        format="json",
    )
    assert response.status_code == 403


def test_conversation_assignment_rejects_user_from_another_company(tenant_data):
    response = api_client(tenant_data["user"]).post(
        company_url(
            tenant_data["company"].pk,
            f"conversations/{tenant_data['conversation'].pk}/assign/",
        ),
        {"user_id": tenant_data["other"].pk},
        format="json",
    )
    assert response.status_code == 400
    assert not tenant_data["conversation"].assigned_to


@patch("saas.api.analyze_conversation.delay")
def test_manual_message_sends_once_and_pauses_ai(analyze, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.manual-inbound", direction=Message.Direction.INBOUND,
        text="Tenho uma dúvida", sent_at=timezone.now(),
    )
    client = api_client(tenant_data["user"])
    path = company_url(
        tenant_data["company"].pk,
        f"conversations/{tenant_data['conversation'].pk}/messages/",
    )
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch(
        "saas.api.send_whatsapp_text", return_value="wamid.manual"
    ) as send:
        lock_factory.return_value.acquire.return_value = True
        first = client.post(
            path,
            {"text": "Olá, posso ajudar?"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="message-once",
        )
        replay = client.post(
            path,
            {"text": "Olá, posso ajudar?"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="message-once",
        )

    assert first.status_code == 201
    assert replay.status_code == 200
    assert first.data["external_id"] == "wamid.manual"
    assert first.data["status"] == Message.Status.SENT
    assert Message.objects.filter(conversation=tenant_data["conversation"]).count() == 2
    tenant_data["conversation"].refresh_from_db()
    assert tenant_data["conversation"].ai_paused
    send.assert_called_once()
    analyze.assert_called_once_with(tenant_data["conversation"].pk)


@patch("saas.api.analyze_conversation.delay")
def test_manual_message_generates_idempotency_key_when_header_is_missing(analyze, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.no-key-inbound", direction=Message.Direction.INBOUND,
        text="Tenho uma dúvida", sent_at=timezone.now(),
    )
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch(
        "saas.api.send_whatsapp_text", return_value="wamid.with-server-key"
    ):
        lock_factory.return_value.acquire.return_value = True
        response = api_client(tenant_data["user"]).post(
            company_url(
                tenant_data["company"].pk,
                f"conversations/{tenant_data['conversation'].pk}/messages/",
            ),
            {"text": "Mensagem sem chave do navegador"},
            format="json",
        )

    assert response.status_code == 201
    message = Message.objects.get(external_id="wamid.with-server-key")
    assert message.idempotency_key.startswith("server:")
    analyze.assert_called_once_with(tenant_data["conversation"].pk)


def test_manual_message_unknown_result_is_persisted_without_unsafe_retry(tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.failed-inbound", direction=Message.Direction.INBOUND,
        text="Tenho uma dúvida", sent_at=timezone.now(),
    )
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch(
        "saas.api.send_whatsapp_text", side_effect=RuntimeError("offline")
    ):
        lock_factory.return_value.acquire.return_value = True
        response = api_client(tenant_data["user"]).post(
            company_url(
                tenant_data["company"].pk,
                f"conversations/{tenant_data['conversation'].pk}/messages/",
            ),
            {"text": "Mensagem"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="message-failed",
        )
    assert response.status_code == 502
    message = Message.objects.get(idempotency_key="message-failed")
    assert message.status == Message.Status.PENDING
    assert "incerto" in response.data["detail"].lower()


def test_manual_message_definitive_rejection_is_failed(tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.rejected-inbound", direction=Message.Direction.INBOUND,
        sent_at=timezone.now(),
    )
    request = httpx.Request("POST", "https://graph.facebook.com/test/messages")
    rejection = httpx.HTTPStatusError(
        "rejected", request=request,
        response=httpx.Response(400, request=request),
    )
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch(
        "saas.api.send_whatsapp_text", side_effect=rejection,
    ):
        lock_factory.return_value.acquire.return_value = True
        response = api_client(tenant_data["user"]).post(
            company_url(tenant_data["company"].pk, f"conversations/{tenant_data['conversation'].pk}/messages/"),
            {"text": "Mensagem rejeitada"}, format="json", HTTP_IDEMPOTENCY_KEY="message-rejected",
        )
    assert response.status_code == 502
    assert Message.objects.get(idempotency_key="message-rejected").status == Message.Status.FAILED


def test_manual_message_does_not_race_with_ai_lock(tenant_data):
    with patch("saas.api.conversation_ai_lock") as lock_factory:
        lock_factory.return_value.acquire.return_value = False
        response = api_client(tenant_data["user"]).post(
            company_url(
                tenant_data["company"].pk,
                f"conversations/{tenant_data['conversation'].pk}/messages/",
            ),
            {"text": "Mensagem"},
            format="json",
            HTTP_IDEMPOTENCY_KEY="message-during-ai",
        )

    assert response.status_code == 409
    assert not Message.objects.filter(idempotency_key="message-during-ai").exists()
    tenant_data["conversation"].refresh_from_db()
    assert not tenant_data["conversation"].ai_paused


def test_manual_message_outside_window_is_blocked(tenant_data):
    client = api_client(tenant_data["user"])
    path = company_url(
        tenant_data["company"].pk,
        f"conversations/{tenant_data['conversation'].pk}/messages/",
    )
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch("saas.api.send_whatsapp_text") as send:
        lock_factory.return_value.acquire.return_value = True
        response = client.post(path, {"text": "Mensagem fora da janela"}, format="json", HTTP_IDEMPOTENCY_KEY="outside-window")
    assert response.status_code == 409
    assert "janela" in response.data["detail"].lower()
    assert not Message.objects.filter(idempotency_key="outside-window").exists()
    send.assert_not_called()


@patch("saas.api.analyze_conversation.delay")
def test_manual_message_attempt_lookup_and_key_payload_are_tenant_scoped(analyze, tenant_data):
    Message.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        external_id="wamid.lookup-inbound", direction=Message.Direction.INBOUND,
        sent_at=timezone.now(),
    )
    client = api_client(tenant_data["user"])
    base = company_url(tenant_data["company"].pk, f"conversations/{tenant_data['conversation'].pk}/messages/")
    with patch("saas.api.conversation_ai_lock") as lock_factory, patch("saas.api.send_whatsapp_text", return_value="wamid.lookup") as send:
        lock_factory.return_value.acquire.return_value = True
        first = client.post(base, {"text": "Texto original"}, format="json", HTTP_IDEMPOTENCY_KEY="lookup-key")
        changed = client.post(base, {"text": "Texto alterado"}, format="json", HTTP_IDEMPOTENCY_KEY="lookup-key")
    assert first.status_code == 201
    assert changed.status_code == 400
    lookup = client.get(base + "attempt/?key=lookup-key")
    assert lookup.status_code == 200
    assert lookup.data["external_id"] == "wamid.lookup"
    other = api_client(tenant_data["other"]).get(base + "attempt/?key=lookup-key")
    assert other.status_code == 404
    send.assert_called_once()


@patch("saas.api.send_whatsapp_template", return_value="wamid.template")
@patch("saas.api.list_static_utility_templates")
def test_approved_template_can_open_outside_customer_window_only_with_consent(
    templates, send, tenant_data,
):
    templates.return_value = [{"name": "retorno_pedido", "language": "pt_BR", "body": "Temos uma atualização do pedido."}]
    client = api_client(tenant_data["user"])
    path = company_url(tenant_data["company"].pk, f"conversations/{tenant_data['conversation'].pk}/templates/")
    payload = {"name": "retorno_pedido", "language": "pt_BR"}
    assert client.post(path, payload, format="json", HTTP_IDEMPOTENCY_KEY="template-1").status_code == 400
    contact = tenant_data["contact"]
    contact.follow_up_consent_at = timezone.now()
    contact.follow_up_consent_source = "Cliente autorizou retorno por WhatsApp"
    contact.save(update_fields=("follow_up_consent_at", "follow_up_consent_source"))
    first = client.post(path, payload, format="json", HTTP_IDEMPOTENCY_KEY="template-1")
    second = client.post(path, payload, format="json", HTTP_IDEMPOTENCY_KEY="template-1")
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.data["external_id"] == "wamid.template"
    assert Message.objects.filter(idempotency_key="template-1").count() == 1
    assert api_client(tenant_data["other"]).get(path).status_code == 404
    send.assert_called_once()


def test_contact_search_is_scoped_to_company(tenant_data):
    Contact.objects.create(company=tenant_data["company_b"], wa_id="term", name="Cliente Especial")
    response = api_client(tenant_data["user"]).get(
        company_url(tenant_data["company"].pk, "contacts/?search=Cliente%20Especial")
    )
    assert response.status_code == 200
    assert response.data["count"] == 0


def test_contact_crud_uses_whatsapp_id_only_on_creation(tenant_data):
    client = api_client(tenant_data["user"])
    path = company_url(tenant_data["company"].pk, "contacts/")
    created = client.post(
        path,
        {"name": "Novo contato", "phone": "+5511987654321", "wa_id": "5511987654321"},
        format="json",
    )
    assert created.status_code == 201
    contact_id = created.data["id"]
    assert created.data["wa_id"] == "5511987654321"

    detail = client.get(f"{path}{contact_id}/")
    assert detail.status_code == 200
    updated = client.patch(
        f"{path}{contact_id}/",
        {"name": "Nome atualizado", "phone": "+5511976543210", "wa_id": "nao-alterar"},
        format="json",
    )
    assert updated.status_code == 200
    assert updated.data["name"] == "Nome atualizado"
    assert updated.data["wa_id"] == "5511987654321"

    duplicate = client.post(
        path,
        {"name": "Duplicado", "wa_id": "5511987654321"},
        format="json",
    )
    assert duplicate.status_code == 400
    assert "wa_id" in duplicate.data

    protected_delete = client.delete(f"{path}{tenant_data['contact'].pk}/")
    assert protected_delete.status_code == 400
    assert "relacionado" in protected_delete.data["detail"]


def test_document_upload_validates_extension_and_schedules_processing(
    tenant_data, tmp_path, settings, django_capture_on_commit_callbacks
):
    settings.MEDIA_ROOT = tmp_path
    knowledge_base = KnowledgeBase.objects.create(company=tenant_data["company"], name="Atendimento")
    client = api_client(tenant_data["user"])
    path = company_url(tenant_data["company"].pk, f"knowledge-bases/{knowledge_base.pk}/documents/")
    invalid = client.post(
        path,
        {"title": "Executável", "file": SimpleUploadedFile("script.exe", b"no")},
        format="multipart",
    )
    assert invalid.status_code == 400

    with patch("saas.api.process_document.delay") as enqueue:
        with django_capture_on_commit_callbacks(execute=True):
            valid = client.post(
                path,
                {"title": "Política", "file": SimpleUploadedFile("politica.txt", b"Conteudo")},
                format="multipart",
            )
    assert valid.status_code == 201
    document = KnowledgeDocument.objects.get(pk=valid.data["id"])
    assert document.company_id == tenant_data["company"].pk
    assert document.status == KnowledgeDocument.Status.PENDING
    enqueue.assert_called_once_with(document.pk)
    document.file.delete(save=False)


def test_document_reprocess_is_company_scoped_and_queued(tenant_data, django_capture_on_commit_callbacks):
    base = KnowledgeBase.objects.create(company=tenant_data["company"], name="Reprocessamento")
    other_base = KnowledgeBase.objects.create(company=tenant_data["company_b"], name="Privada")
    document = KnowledgeDocument.objects.create(
        company=tenant_data["company"],
        knowledge_base=base,
        title="Guia",
        file=SimpleUploadedFile("guia.txt", b"Conteudo"),
        status=KnowledgeDocument.Status.FAILED,
        error="Falha temporária",
    )
    client = api_client(tenant_data["user"])
    path = company_url(
        tenant_data["company"].pk,
        f"knowledge-bases/{base.pk}/documents/{document.pk}/reprocess/",
    )
    with patch("saas.api.process_document.delay") as enqueue:
        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(path)

    assert response.status_code == 202
    document.refresh_from_db()
    assert document.status == KnowledgeDocument.Status.PENDING
    assert document.error == ""
    enqueue.assert_called_once_with(document.pk)

    cross_company = client.post(
        company_url(
            tenant_data["company_b"].pk,
            f"knowledge-bases/{other_base.pk}/documents/{document.pk}/reprocess/",
        )
    )
    assert cross_company.status_code == 404
    document.file.delete(save=False)


def test_member_can_only_be_added_to_current_company(tenant_data):
    response = api_client(tenant_data["user"]).post(
        company_url(tenant_data["company"].pk, "members/"),
        {"username": tenant_data["other"].username, "role": "agent"},
        format="json",
    )
    assert response.status_code == 201
    assert Membership.objects.filter(company=tenant_data["company"], user=tenant_data["other"]).exists()


def test_auth_login_and_session_endpoints(client):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user("login-user", password="test-password")
    csrf = client.get("/api/v1/auth/csrf/")
    assert csrf.status_code == 200
    response = client.post(
        "/api/v1/auth/login/",
        {"username": user.username, "password": "test-password"},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert client.get("/api/v1/auth/me/").status_code == 200
    assert client.post("/api/v1/auth/refresh/").status_code == 200
    assert client.post("/api/v1/auth/logout/").status_code == 204


def test_session_refresh_preserves_in_flight_requests_and_extends_cookie(client):
    user = get_user_model().objects.create_user("renew-user", password="test-password")
    assert client.post(
        "/api/v1/auth/login/", {"username": user.username, "password": "test-password"},
        content_type="application/json",
    ).status_code == 200
    cookie_name = settings.SESSION_COOKIE_NAME
    original_key = client.cookies[cookie_name].value
    concurrent_client = APIClient()
    concurrent_client.cookies[cookie_name] = original_key

    refreshed = client.post("/api/v1/auth/refresh/")
    assert refreshed.status_code == 200
    assert client.cookies[cookie_name].value == original_key
    assert refreshed.cookies[cookie_name]["max-age"] == settings.SESSION_COOKIE_AGE
    assert concurrent_client.get("/api/v1/auth/me/").status_code == 200

    assert client.post("/api/v1/auth/logout/").status_code == 204
    assert concurrent_client.get("/api/v1/auth/me/").status_code in {401, 403}


def test_session_refresh_does_not_revive_expired_session(client):
    user = get_user_model().objects.create_user("expired-renew-user", password="test-password")
    assert client.post(
        "/api/v1/auth/login/", {"username": user.username, "password": "test-password"},
        content_type="application/json",
    ).status_code == 200
    cookie_name = settings.SESSION_COOKIE_NAME
    key = client.cookies[cookie_name].value
    Session.objects.filter(session_key=key).update(expire_date=timezone.now() - timedelta(seconds=1))

    assert client.post("/api/v1/auth/refresh/").status_code in {401, 403}
    assert Session.objects.filter(session_key=key, expire_date__gt=timezone.now()).count() == 0


def test_order_detail_is_tenant_scoped_and_exposes_contact_for_sale(tenant_data):
    order = Order.objects.create(
        company=tenant_data["company"], conversation=tenant_data["conversation"],
        status=Order.Status.APPROVED,
    )
    path = company_url(tenant_data["company"].pk, f"orders/{order.pk}/")
    own = api_client(tenant_data["user"]).get(path)
    assert own.status_code == 200
    assert own.data["contact_id"] == tenant_data["contact"].pk
    assert api_client(tenant_data["other"]).get(path).status_code in {403, 404}


def test_session_login_requires_csrf_and_accepts_email(db):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user(
        "csrf-user", email="csrf@example.com", password="secure-test-password"
    )
    client = APIClient(enforce_csrf_checks=True)
    csrf_response = client.get("/api/v1/auth/csrf/")
    csrf_token = csrf_response.cookies["csrftoken"].value

    rejected = client.post(
        "/api/v1/auth/login/",
        {"username": user.email, "password": "secure-test-password"},
        format="json",
    )
    assert rejected.status_code == 403

    accepted = client.post(
        "/api/v1/auth/login/",
        {"username": user.email, "password": "secure-test-password"},
        format="json",
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert accepted.status_code == 200
    assert accepted.data["user"]["username"] == user.username
