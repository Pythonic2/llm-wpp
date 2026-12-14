import hashlib
import hmac
import json
import uuid

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from .coexistence import process_account_update, process_app_contacts, process_app_echoes
from .events import queue_change
from .follow_up import is_opt_out_message
from .message_time import whatsapp_timestamp
from .models import CoexistenceWebhookBatch, Contact, Conversation, FollowUpAttempt, Message, Order, WhatsAppNumber
from .tasks import analyze_conversation, answer_inbound_message, process_coexistence_history, store_inbound_attachment


def _valid_signature(request):
    if not settings.WHATSAPP_APP_SECRET: return False
    received = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(settings.WHATSAPP_APP_SECRET.encode(), request.body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(received, expected)


@csrf_exempt
def whatsapp_webhook(request):
    if request.method == "GET":
        if settings.WHATSAPP_VERIFY_TOKEN and request.GET.get("hub.mode") == "subscribe" and hmac.compare_digest(request.GET.get("hub.verify_token", ""), settings.WHATSAPP_VERIFY_TOKEN):
            return HttpResponse(request.GET.get("hub.challenge", ""))
        return HttpResponse(status=403)
    if request.method != "POST": return HttpResponse(status=405)
    if not _valid_signature(request): return HttpResponse(status=403)
    try: payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError): return JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(payload, dict) or not isinstance(payload.get("entry", []), list):
        return JsonResponse({"error": "invalid payload"}, status=400)
    for entry in payload.get("entry", []):
        if not isinstance(entry, dict): continue
        for change in entry.get("changes", []):
            if not isinstance(change, dict): continue
            value = change.get("value", {})
            if not isinstance(value, dict): continue
            metadata = value.get("metadata", {})
            if not isinstance(metadata, dict): continue
            phone_id = metadata.get("phone_number_id")
            if change.get("field") == "account_update" and not phone_id:
                for related in WhatsAppNumber.objects.filter(business_account_id=str(entry.get("id", ""))):
                    process_account_update(related, value)
                continue
            number = WhatsAppNumber.objects.filter(phone_number_id=phone_id, is_active=True).first() if phone_id else None
            if not number: continue
            if entry.get("id") and number.business_account_id and str(entry["id"]) != number.business_account_id:
                continue
            if change.get("field") == "account_update":
                process_account_update(number, value)
                continue
            if change.get("field") == "smb_message_echoes":
                process_app_echoes(number, value)
                continue
            if change.get("field") == "smb_app_state_sync":
                process_app_contacts(number, value)
                continue
            if change.get("field") == "history":
                if number.connection_mode == "coexistence":
                    fingerprint = hashlib.sha256(json.dumps(
                        {"number_id": number.pk, "value": value}, sort_keys=True, separators=(",", ":"),
                    ).encode()).hexdigest()
                    batch, _ = CoexistenceWebhookBatch.objects.get_or_create(
                        fingerprint=fingerprint, defaults={"number": number, "payload": value},
                    )
                    if batch.processed_at is None:
                        transaction.on_commit(lambda pk=batch.pk: process_coexistence_history.delay(pk))
                continue
            if change.get("field") not in (None, "messages"):
                continue
            for status_item in value.get("statuses", []):
                message_status = status_item.get("status")
                if message_status in {Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ, Message.Status.FAILED}:
                    message = Message.objects.filter(
                        company=number.company, conversation__whatsapp_number=number,
                        external_id=status_item.get("id", ""),
                    ).first()
                    if message is not None:
                        Message.objects.filter(pk=message.pk).update(
                            status=message_status,
                            raw_payload={**message.raw_payload, "delivery_status": status_item},
                        )
                        queue_change(
                            company_id=number.company_id, kind="message",
                            conversation_id=message.conversation_id, direction=message.direction,
                        )
                        if ((message.idempotency_key or "").startswith("order-decision:")
                                and message_status == Message.Status.FAILED):
                            try:
                                order_id = uuid.UUID(message.idempotency_key.removeprefix("order-decision:"))
                            except ValueError:
                                order_id = None
                            if order_id:
                                Order.objects.filter(pk=order_id, company=number.company).update(
                                    customer_notice_status=Order.CustomerNoticeStatus.FAILED,
                                    customer_notice_error="A Meta informou falha na entrega. Verifique a conversa antes de tentar novamente.",
                                )
                                queue_change(company_id=number.company_id, kind="order")
            profiles = {
                str(item.get("wa_id") or (f"bsuid:{item['user_id']}" if item.get("user_id") else "")):
                item.get("profile", {}).get("name", "")
                for item in value.get("contacts", []) if isinstance(item, dict)
            }
            for item in value.get("messages", []):
                if not isinstance(item, dict): continue
                external_id = item.get("id")
                wa_id = item.get("from") or (f"bsuid:{item['from_user_id']}" if item.get("from_user_id") else "")
                if not external_id or len(str(external_id)) > 128 or not wa_id or len(str(wa_id)) > 64: continue
                with transaction.atomic():
                    contact_defaults = {}
                    profile_name = str(profiles.get(str(wa_id)) or "").strip()
                    if profile_name:
                        contact_defaults["name"] = profile_name[:160]
                    sender_phone = str(item.get("from") or "").strip()
                    if sender_phone:
                        contact_defaults["phone"] = sender_phone[:32]
                    contact, _ = Contact.objects.update_or_create(
                        company=number.company, wa_id=wa_id, defaults=contact_defaults,
                    )
                    conversation, _ = Conversation.objects.get_or_create(
                        company=number.company, whatsapp_number=number, contact=contact,
                        defaults={"business_unit_id": number.business_unit_id},
                    )
                    message_type = item.get("type", "unknown")
                    ai_eligible = not str(wa_id).startswith("bsuid:")
                    media_payload = item.get(message_type, {}) if message_type in {"audio", "image", "document", "video"} else {}
                    text = item.get("text", {}).get("body", "") or media_payload.get("caption", "")
                    opted_out = message_type == "text" and is_opt_out_message(text)
                    if opted_out:
                        contact.follow_up_consent_at = None
                        contact.follow_up_consent_source = ""
                        contact.follow_up_opted_out_at = timezone.now()
                        contact.save(update_fields=("follow_up_consent_at", "follow_up_consent_source", "follow_up_opted_out_at", "updated_at"))
                        ai_eligible = False
                    ai_status = Message.AIStatus.QUEUED if ai_eligible and message_type in {"text", "audio", "image", "document"} else Message.AIStatus.SKIPPED
                    message_time = whatsapp_timestamp(item.get("timestamp")) or timezone.now()
                    message, created = Message.objects.get_or_create(external_id=external_id, defaults={"company": number.company, "conversation": conversation, "direction": Message.Direction.INBOUND, "message_type": message_type, "text": text, "source_media_id": media_payload.get("id", ""), "raw_payload": item, "ai_status": ai_status, "sent_at": message_time})
                    if created:
                        if conversation.status == Conversation.Status.CLOSED:
                            # A nova entrada precisa voltar à fila. Uma pausa manual
                            # da IA permanece até o atendente reativá-la.
                            conversation.status = Conversation.Status.OPEN
                            conversation.save(update_fields=("status",))
                        if not opted_out:
                            recent_follow_up = FollowUpAttempt.objects.filter(
                                company=number.company, conversation=conversation,
                                status=FollowUpAttempt.Status.SENT,
                                sent_at__lte=message_time, responded_at__isnull=True,
                            ).order_by("-sent_at").first()
                            if recent_follow_up:
                                FollowUpAttempt.objects.filter(pk=recent_follow_up.pk).update(responded_at=message_time)
                        fields = []
                        if conversation.last_message_at is None or message_time > conversation.last_message_at:
                            conversation.last_message_at = message_time
                            fields.append("last_message_at")
                        if ai_eligible and conversation.first_eligible_inbound_at is None:
                            conversation.first_eligible_inbound_at = message_time
                            fields.append("first_eligible_inbound_at")
                        if fields:
                            conversation.save(update_fields=fields)
                        if ai_eligible:
                            transaction.on_commit(lambda pk=message.pk: answer_inbound_message.delay(pk))
                        if message_type in {"document", "audio"}:
                            transaction.on_commit(lambda pk=message.pk: store_inbound_attachment.delay(pk))
                        if ai_eligible and message_type == "text":
                            transaction.on_commit(lambda pk=conversation.pk: analyze_conversation.delay(pk))
    return JsonResponse({"status": "ok"})
