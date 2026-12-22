from django.contrib.auth import get_user_model
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.db.models.functions import Coalesce
from datetime import timedelta
from rest_framework import serializers

from .models import (
    Company,
    Contact,
    Conversation,
    KnowledgeBase,
    KnowledgeDocument,
    MediaAsset,
    MediaCategory,
    Membership,
    Message,
    Order,
    WhatsAppNumber,
)
from .services import normalize_whatsapp_recipient

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    must_change_password = serializers.SerializerMethodField()

    def get_must_change_password(self, user):
        return getattr(getattr(user, "staff_password_state", None), "must_change_password", False)

    class Meta:
        model = User
        fields = ("id", "username", "email", "first_name", "last_name", "must_change_password")


class SessionUserSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        fields = UserSerializer.Meta.fields + ("is_superuser", "is_staff")


class MembershipSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)

    class Meta:
        model = Membership
        fields = ("id", "user", "role")


class CompanySerializer(serializers.ModelSerializer):
    role = serializers.CharField(read_only=True)

    class Meta:
        model = Company
        fields = ("id", "name", "slug", "business_profile", "created_at", "role")
        read_only_fields = fields


class CompanyAISettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = (
            "ai_instructions",
            "hot_lead_notifications_enabled",
            "order_notifications_enabled",
            "hot_lead_notification_phone",
            "warm_follow_up_enabled",
            "business_profile",
            "estimated_tax_percent",
            "desired_margin_percent",
        )

    def validate_estimated_tax_percent(self, value):
        if value is not None and not 0 <= value <= 100:
            raise serializers.ValidationError("Informe um percentual entre 0 e 100.")
        return value

    def validate_desired_margin_percent(self, value):
        if value is not None and not 0 <= value <= 100:
            raise serializers.ValidationError("Informe um percentual entre 0 e 100.")
        return value

    def validate_ai_instructions(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Escreva pelo menos uma instrução para o atendimento.")
        return value

    def validate_hot_lead_notification_phone(self, value):
        value = value.strip()
        digits = "".join(character for character in value if character.isdigit())
        if value and not 8 <= len(digits) <= 15:
            raise serializers.ValidationError("Informe um WhatsApp válido, com DDI e DDD.")
        return normalize_whatsapp_recipient(digits) if value else ""

    def validate(self, attrs):
        attrs = super().validate(attrs)
        enabled = attrs.get(
            "hot_lead_notifications_enabled",
            getattr(self.instance, "hot_lead_notifications_enabled", False),
        )
        phone = attrs.get(
            "hot_lead_notification_phone",
            getattr(self.instance, "hot_lead_notification_phone", ""),
        )
        orders_enabled = attrs.get(
            "order_notifications_enabled",
            getattr(self.instance, "order_notifications_enabled", False),
        )
        if (enabled or orders_enabled) and not phone:
            raise serializers.ValidationError(
                {"hot_lead_notification_phone": "Cadastre o WhatsApp que receberá os alertas."}
            )
        return attrs


class ContactSerializer(serializers.ModelSerializer):
    wa_id = serializers.CharField(required=False, allow_blank=True, default="")

    class Meta:
        model = Contact
        fields = ("id", "name", "phone", "wa_id", "service_address", "date_of_birth",
                  "birthday_marketing_consent_at", "birthday_marketing_opted_out_at",
                  "follow_up_consent_at", "follow_up_consent_source", "follow_up_opted_out_at",
                  "created_at", "updated_at")
        read_only_fields = ("id", "birthday_marketing_consent_at", "birthday_marketing_opted_out_at",
                            "follow_up_consent_at", "follow_up_consent_source", "follow_up_opted_out_at",
                            "created_at", "updated_at")
        validators = ()

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None:
            fields["wa_id"].read_only = True
        return fields

    def validate_wa_id(self, value):
        company = self.context.get("company")
        if value and company and Contact.objects.filter(company=company, wa_id=value).exclude(
            pk=getattr(self.instance, "pk", None)
        ).exists():
            raise serializers.ValidationError("Já existe um contato com este WhatsApp ID.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance is None and not any(str(attrs.get(name, "")).strip() for name in ("name", "phone", "wa_id")):
            raise serializers.ValidationError("Informe nome, telefone ou WhatsApp ID.")
        return attrs


class WhatsAppNumberSerializer(serializers.ModelSerializer):
    business_unit_id = serializers.UUIDField(read_only=True)
    last_inbound_at = serializers.SerializerMethodField()
    last_outbound_at = serializers.SerializerMethodField()
    outbound_failures_24h = serializers.SerializerMethodField()

    def _last_message_at(self, obj, direction):
        message = Message.objects.filter(
            company_id=obj.company_id, conversation__whatsapp_number=obj,
            direction=direction,
        ).annotate(event_at=Coalesce("sent_at", "created_at")).order_by("-event_at", "-pk").first()
        return message.event_at if message else None

    def get_last_inbound_at(self, obj):
        return self._last_message_at(obj, Message.Direction.INBOUND)

    def get_last_outbound_at(self, obj):
        return self._last_message_at(obj, Message.Direction.OUTBOUND)

    def get_outbound_failures_24h(self, obj):
        return Message.objects.filter(
            company_id=obj.company_id, conversation__whatsapp_number=obj,
            direction=Message.Direction.OUTBOUND, status=Message.Status.FAILED,
            created_at__gte=timezone.now() - timedelta(hours=24),
        ).count()

    class Meta:
        model = WhatsAppNumber
        fields = (
            "id",
            "phone_number_id",
            "display_phone_number",
            "business_account_id",
            "business_account_name",
            "business_unit_id",
            "connection_mode",
            "connection_state",
            "connected_at",
            "last_synced_at",
            "contacts_sync_request_id",
            "history_sync_request_id",
            "connection_error",
            "last_inbound_at", "last_outbound_at", "outbound_failures_24h",
            "ai_enabled",
            "pause_ai_on_app_echo",
            "is_active",
            "created_at",
        )
        read_only_fields = ("id", "business_account_name", "connection_mode", "connection_state", "connected_at", "last_synced_at", "contacts_sync_request_id", "history_sync_request_id", "connection_error", "last_inbound_at", "last_outbound_at", "outbound_failures_24h", "created_at")

    def get_fields(self):
        fields = super().get_fields()
        if isinstance(self.instance, WhatsAppNumber) and self.instance.connection_mode != "manual":
            fields["phone_number_id"].read_only = True
            fields["display_phone_number"].read_only = True
            fields["business_account_id"].read_only = True
        return fields

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.connection_state == "disconnected" and attrs.get("is_active"):
            raise serializers.ValidationError("Reconecte o número pela Meta antes de ativá-lo.")
        return attrs


class OrderSerializer(serializers.ModelSerializer):
    business_unit_id = serializers.UUIDField(read_only=True)
    contact_id = serializers.IntegerField(source="conversation.contact_id", read_only=True)
    customer_name = serializers.CharField(source="conversation.contact.name", read_only=True)
    customer_phone = serializers.SerializerMethodField()
    approved_by = UserSerializer(read_only=True)
    checkout_state = serializers.SerializerMethodField()
    checkout_environment = serializers.CharField(source="merchant_checkout.connection.environment", read_only=True, default=None)
    checkout_url = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = (
            "id", "business_unit_id", "conversation", "contact_id", "customer_name", "customer_phone", "status", "items",
            "subtotal", "discount_amount", "surcharge_amount", "shipping_amount", "total",
            "payment_provider", "payment_method", "installments", "payment_expires_at", "commercial_notes",
            "requested_for", "notes", "summary", "request_context", "approved_by", "decided_at",
            "customer_notice_status", "customer_notice_error", "customer_notice_sent_at", "checkout_state", "checkout_url",
            "checkout_environment", "created_at", "updated_at",
        )
        read_only_fields = fields

    def get_customer_phone(self, obj):
        return obj.conversation.contact.phone or obj.conversation.contact.wa_id

    def get_checkout_state(self, obj):
        from .models import MerchantCheckout
        try:
            return obj.merchant_checkout.state
        except MerchantCheckout.DoesNotExist:
            return None

    def get_checkout_url(self, obj):
        from .models import MerchantCheckout
        from django.conf import settings
        try:
            return settings.GESTTECH_PUBLIC_URL.rstrip("/") + f"/order/{obj.merchant_checkout.public_token}"
        except MerchantCheckout.DoesNotExist:
            return None


class ConversationSerializer(serializers.ModelSerializer):
    unread_count = serializers.SerializerMethodField()
    business_unit_id = serializers.UUIDField(read_only=True)
    contact = ContactSerializer(read_only=True)
    assigned_to = UserSerializer(read_only=True)
    assigned_to_id = serializers.PrimaryKeyRelatedField(
        source="assigned_to", queryset=User.objects.all(), write_only=True, allow_null=True, required=False
    )
    whatsapp_number = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Conversation
        fields = (
            "id",
            "business_unit_id",
            "contact",
            "whatsapp_number",
            "status",
            "lead_stage",
            "lead_data",
            "lead_temperature",
            "purchase_intent_score",
            "analysis_summary",
            "buying_signals",
            "objections",
            "recommended_action",
            "analyzed_at",
            "opportunity_status",
            "next_follow_up_at",
            "follow_up_completed_at",
            "ai_paused",
            "ai_paused_at",
            "assigned_to",
            "assigned_to_id",
            "last_message_at",
            "unread_count",
            "created_at",
        )
        read_only_fields = (
            "id", "contact", "whatsapp_number", "lead_temperature", "purchase_intent_score",
            "analysis_summary", "buying_signals", "objections", "recommended_action", "analyzed_at",
            "opportunity_status", "next_follow_up_at", "follow_up_completed_at", "ai_paused_at",
            "last_message_at", "created_at",
        )

    def get_unread_count(self, obj):
        return self.context.get("unread_counts", {}).get(obj.pk, 0)


class MessageSerializer(serializers.ModelSerializer):
    attachment_url = serializers.SerializerMethodField()

    def get_attachment_url(self, obj):
        if not obj.attachment and not (obj.source_media_id and obj.message_type in {"image", "video"}):
            return ""
        return (
            f"/api/v1/companies/{obj.company_id}/conversations/{obj.conversation_id}/"
            f"messages/{obj.pk}/attachment/"
        )

    class Meta:
        model = Message
        fields = (
            "id",
            "external_id",
            "direction",
            "message_type",
            "text",
            "transcription",
            "source_media_id",
            "attachment_url",
            "attachment_name",
            "attachment_mime_type",
            "attachment_size",
            "attachment_error",
            "media_asset",
            "status",
            "ai_status",
            "response_to",
            "created_at",
            "sent_at",
        )
        read_only_fields = fields


class KnowledgeBaseSerializer(serializers.ModelSerializer):
    business_unit_id = serializers.UUIDField(read_only=True)
    class Meta:
        model = KnowledgeBase
        fields = ("id", "business_unit_id", "name", "is_active", "created_at")
        read_only_fields = ("id", "business_unit_id", "created_at")


class KnowledgeDocumentSerializer(serializers.ModelSerializer):
    file = serializers.FileField(write_only=True, required=False)
    file_name = serializers.SerializerMethodField()

    class Meta:
        model = KnowledgeDocument
        fields = ("id", "title", "file", "file_name", "status", "error", "created_at")
        read_only_fields = ("id", "file_name", "status", "error", "created_at")

    def get_file_name(self, obj):
        return obj.file.name.rsplit("/", 1)[-1] if obj.file else ""

    def validate_file(self, value):
        if value.name.rsplit(".", 1)[-1].lower() not in {"pdf", "txt", "csv"}:
            raise serializers.ValidationError("Use PDF, TXT ou CSV.")
        return value

    def validate(self, attrs):
        if self.instance is None and not attrs.get("file"):
            raise serializers.ValidationError({"file": "Este campo é obrigatório."})
        if self.instance is not None and attrs.get("file"):
            raise serializers.ValidationError({"file": "Crie uma nova mídia para substituir o arquivo."})
        return attrs

    def create(self, validated_data):
        validated_data["company_id"] = self.context["company_id"]
        validated_data["knowledge_base"] = self.context["knowledge_base"]
        document = KnowledgeDocument(**validated_data)
        try:
            document.full_clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict) from exc
        document.save()
        return document


class MediaCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MediaCategory
        fields = ("id", "name", "parent", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_parent(self, value):
        company = self.context["company"]
        if value and value.company_id != company.pk:
            raise serializers.ValidationError("Categoria pai pertence a outra empresa.")
        return value

    def create(self, validated_data):
        validated_data["company"] = self.context["company"]
        return super().create(validated_data)


MEDIA_MIME_TYPES = {
    "image/jpeg": MediaAsset.FileType.IMAGE,
    "image/png": MediaAsset.FileType.IMAGE,
    "image/webp": MediaAsset.FileType.IMAGE,
    "image/gif": MediaAsset.FileType.IMAGE,
    "video/mp4": MediaAsset.FileType.VIDEO,
    "video/3gpp": MediaAsset.FileType.VIDEO,
    "application/pdf": MediaAsset.FileType.DOCUMENT,
}


def _sniff_media_mime(upload):
    header = upload.read(16)
    upload.seek(0)
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header[:4] == b"GIF8":
        return "image/gif"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header.startswith(b"%PDF-"):
        return "application/pdf"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "video/3gpp" if header[8:11] == b"3gp" else "video/mp4"
    return ""


class MediaAssetSerializer(serializers.ModelSerializer):
    business_unit_id = serializers.UUIDField(read_only=True)
    file = serializers.FileField(write_only=True, required=False)
    category_name = serializers.CharField(source="category.name", read_only=True)
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = MediaAsset
        fields = (
            "id", "business_unit_id", "name", "description", "category", "category_name", "tags", "keywords",
            "file", "download_url", "file_type", "mime_type", "size", "product_service",
            "search_text", "is_active", "allow_ai_send", "status", "error",
            "meta_media_status", "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "download_url", "file_type", "mime_type", "size", "status", "error",
            "meta_media_status", "created_at", "updated_at",
        )

    def get_download_url(self, obj):
        # Keep the URL on the caller's origin. An absolute URI here can expose
        # the reverse proxy's internal host and make browsers bypass the
        # frontend proxy that owns authentication and routing.
        return f"/api/v1/companies/{obj.company_id}/media-assets/{obj.pk}/download/"

    def validate_category(self, value):
        company = self.context["company"]
        if value and value.company_id != company.pk:
            raise serializers.ValidationError("Categoria pertence a outra empresa.")
        return value

    def validate_tags(self, value):
        if not isinstance(value, list) or len(value) > 30:
            raise serializers.ValidationError("Informe uma lista com no máximo 30 tags.")
        return [str(item).strip()[:80] for item in value if str(item).strip()]

    validate_keywords = validate_tags

    def validate_file(self, value):
        if value.size > settings.MEDIA_LIBRARY_MAX_BYTES:
            raise serializers.ValidationError("Arquivo maior que o limite permitido.")
        detected = _sniff_media_mime(value)
        declared = str(getattr(value, "content_type", "")).lower()
        if detected not in MEDIA_MIME_TYPES or declared != detected:
            raise serializers.ValidationError("Formato ou MIME type inválido.")
        value.detected_mime_type = detected
        return value

    def validate(self, attrs):
        if self.instance is None and not attrs.get("file"):
            raise serializers.ValidationError({"file": "Este campo é obrigatório."})
        return attrs

    def create(self, validated_data):
        upload = validated_data["file"]
        mime_type = upload.detected_mime_type
        validated_data.update(
            company=self.context["company"],
            mime_type=mime_type,
            file_type=MEDIA_MIME_TYPES[mime_type],
            size=upload.size,
            status=MediaAsset.Status.PENDING,
        )
        return super().create(validated_data)
