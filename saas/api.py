import json
import logging
import uuid
from io import BytesIO
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.management.base import CommandError
from django.core.validators import validate_email
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.http import FileResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from redis.exceptions import LockError, RedisError
from rest_framework import generics, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .api_serializers import (
    CompanyAISettingsSerializer,
    CompanySerializer,
    ContactSerializer,
    ConversationSerializer,
    KnowledgeBaseSerializer,
    KnowledgeDocumentSerializer,
    MediaAssetSerializer,
    MediaCategorySerializer,
    MembershipSerializer,
    MessageSerializer,
    OrderSerializer,
    SessionUserSerializer,
    WhatsAppNumberSerializer,
)
from .models import (
    Company,
    AIUsageEvent,
    BusinessUnitEvent,
    CatalogItem,
    Contact,
    Conversation,
    ConversationReadState,
    FollowUpAttempt,
    KnowledgeBase,
    KnowledgeDocument,
    MediaAsset,
    MediaCategory,
    Membership,
    Message,
    Order,
    MerchantCheckout,
    OrderStatusEvent,
    EmbeddedSignupAttempt,
    WhatsAppNumber,
    WhatsAppBusinessAccount,
)
from .services import (
    answer_with_rag, customer_service_window, conversation_ai_lock,
    download_whatsapp_attachment, list_static_utility_templates, retrieve_context,
    send_whatsapp_template, send_whatsapp_text,
)
from .tasks import analyze_conversation, import_catalog_site_task, process_document, process_media_asset, store_inbound_attachment
from .meta import (
    MetaConfigurationError, encrypt_access_token, exchange_embedded_signup_code,
    register_cloud_api_number, request_coexistence_sync, subscribe_app_to_waba,
    verify_embedded_signup_assets,
)
from .billing import accessible_companies, assert_number_capacity, company_billing_available
from .business_units import resolve_unit
from .order_review import decimal_value, prepare_lines, validate_approved_lines
from .team_invites import queue_team_invite
User = get_user_model()
logger = logging.getLogger(__name__)


class StandardPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100


class ConversationMessagePagination(StandardPagination):
    page_size = 50

    def get_page_number(self, request, paginator):
        if request.query_params.get(self.page_query_param) is None:
            return paginator.num_pages or 1
        return super().get_page_number(request, paginator)


def _company_for_request(request, company_id, minimum_role="agent"):
    company = Company.objects.filter(pk=company_id).first()
    if company is None:
        raise NotFound("Empresa não encontrada.")
    if not company_billing_available(company):
        raise NotFound("Empresa ainda não disponível.")
    if request.user.is_superuser:
        return company, None
    membership = Membership.objects.filter(company=company, user=request.user).first()
    if membership is None:
        raise NotFound("Empresa não encontrada.")
    ranks = {"agent": 0, "admin": 1, "owner": 2}
    if ranks[membership.role] < ranks[minimum_role]:
        raise PermissionDenied("Seu papel não permite esta operação.")
    return company, membership


def _company_list(request, company_id, model, minimum_role="agent"):
    company, _ = _company_for_request(request, company_id, minimum_role)
    return company, model.objects.filter(company=company)


def _validated_assignee(company, user):
    if user and not Membership.objects.filter(company=company, user=user).exists():
        raise ValidationError({"assigned_to_id": "O atendente não pertence a esta empresa."})
    return user


class CsrfCookieView(APIView):
    permission_classes = (AllowAny,)

    @method_decorator(ensure_csrf_cookie)
    def get(self, request):
        from django.middleware.csrf import get_token

        return Response({"csrfToken": get_token(request)})


class LoginView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "login"

    @method_decorator(csrf_protect)
    def post(self, request):
        identifier = str(request.data.get("username", request.data.get("email", ""))).strip()
        password = request.data.get("password", "")
        if not identifier or not password:
            raise ValidationError({"detail": "Informe usuário/e-mail e senha."})
        user = authenticate(request, username=identifier, password=password)
        if user is None and "@" in identifier:
            user_by_email = User.objects.filter(email__iexact=identifier).first()
            if user_by_email:
                user = authenticate(request, username=user_by_email.get_username(), password=password)
        if user is None or not user.is_active:
            raise ValidationError({"detail": "Usuário ou senha inválidos."})
        login(request, user)
        memberships = Membership.objects.filter(user=user, company__in=accessible_companies()).select_related("company")
        companies = [
            {**CompanySerializer(membership.company).data, "role": membership.role}
            for membership in memberships
        ]
        if user.is_superuser:
            companies = [
                {**CompanySerializer(company).data, "role": "owner"}
                for company in accessible_companies()
            ]
        return Response({"user": SessionUserSerializer(user).data, "companies": companies})


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class RefreshView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        # Keep in-flight requests authenticated while extending the rolling expiry.
        request.session.modified = True
        return Response({"user": SessionUserSerializer(request.user).data})


class MeView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        memberships = Membership.objects.filter(user=request.user, company__in=accessible_companies()).select_related("company")
        companies = [
            {**CompanySerializer(item.company).data, "role": item.role}
            for item in memberships
        ]
        if request.user.is_superuser:
            companies = [
                {**CompanySerializer(company).data, "role": "owner"}
                for company in accessible_companies()
            ]
        return Response({"user": SessionUserSerializer(request.user).data, "companies": companies})


class CompanyListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.is_superuser:
            companies = accessible_companies()
            roles = {str(item.pk): "owner" for item in companies}
        else:
            memberships = Membership.objects.filter(user=request.user, company__in=accessible_companies()).select_related("company")
            companies = [item.company for item in memberships]
            roles = {str(item.company_id): item.role for item in memberships}
        return Response(
            [
                {**CompanySerializer(company).data, "role": roles[str(company.pk)]}
                for company in companies
            ]
        )


class CompanyDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, membership = _company_for_request(request, company_id)
        data = dict(CompanySerializer(company).data)
        data["ai_instructions"] = company.ai_instructions
        data["hot_lead_notifications_enabled"] = company.hot_lead_notifications_enabled
        data["order_notifications_enabled"] = company.order_notifications_enabled
        data["hot_lead_notification_phone"] = company.hot_lead_notification_phone
        data["warm_follow_up_enabled"] = company.warm_follow_up_enabled
        if membership is None or membership.role in {Membership.Role.OWNER, Membership.Role.ADMIN}:
            data["estimated_tax_percent"] = company.estimated_tax_percent
            data["desired_margin_percent"] = company.desired_margin_percent
            data["has_ai_preview"] = AIUsageEvent.objects.filter(company=company, purpose="ai_preview").exists()
        data["role"] = membership.role if membership else "owner"
        connected_number = WhatsAppNumber.objects.filter(
            company=company, is_active=True, connected_at__isnull=False,
            connection_mode__in=("cloud_api", "coexistence"),
            connection_state__in=("connected", "syncing", "sync_failed", "history_declined"),
        ).exclude(access_token_encrypted="").order_by("-connected_at").first()
        data["integrations"] = {
            "whatsapp_configured": connected_number is not None,
            "whatsapp_connection_mode": connected_number.connection_mode if connected_number else None,
            "whatsapp_connection_state": connected_number.connection_state if connected_number else None,
            "gemini_configured": bool(settings.GEMINI_API_KEY),
            "webhook_path": "/api/webhooks/whatsapp/",
        }
        return Response(data)

    def patch(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        serializer = CompanyAISettingsSerializer(company, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        data = dict(CompanySerializer(company).data)
        data["ai_instructions"] = company.ai_instructions
        data["hot_lead_notifications_enabled"] = company.hot_lead_notifications_enabled
        data["order_notifications_enabled"] = company.order_notifications_enabled
        data["hot_lead_notification_phone"] = company.hot_lead_notification_phone
        data["warm_follow_up_enabled"] = company.warm_follow_up_enabled
        data["estimated_tax_percent"] = company.estimated_tax_percent
        data["desired_margin_percent"] = company.desired_margin_percent
        return Response(data)


class CatalogImportView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "catalog_import"

    def get_throttles(self):
        self.throttle_scope = "catalog_import_status" if self.request.method == "GET" else "catalog_import"
        return super().get_throttles()

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        url = request.data.get("url")
        if not isinstance(url, str) or not url.strip() or len(url) > 2048:
            raise ValidationError({"url": "Informe um link público válido da loja."})
        try:
            from .management.commands.import_catalog_site import _validate_url
            _validate_url(url.strip())
        except CommandError as exc:
            raise ValidationError({"url": str(exc)}) from exc

        unit = resolve_unit(company, request.data.get("business_unit_id"))
        job_id = str(uuid.uuid4())
        cache_key = f"catalog-import-company:{job_id}"
        cache.set(cache_key, str(company.pk), timeout=24 * 60 * 60)
        try:
            import_catalog_site_task.apply_async(
                args=(str(company.pk), url.strip(), str(unit.pk) if unit else None),
                task_id=job_id,
            )
        except Exception:
            cache.delete(cache_key)
            logger.exception("Não foi possível iniciar importação do catálogo; company_id=%s", company.pk)
            return Response({"detail": "Não foi possível iniciar a importação. Tente novamente."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({"job_id": job_id, "status": "PENDING"}, status=status.HTTP_202_ACCEPTED)

    def get(self, request, company_id, job_id):
        company, _ = _company_for_request(request, company_id, "admin")
        if cache.get(f"catalog-import-company:{job_id}") != str(company.pk):
            raise NotFound("Importação não encontrada.")
        result = import_catalog_site_task.AsyncResult(str(job_id))
        payload = {"job_id": str(job_id), "status": result.state}
        if result.state == "PROGRESS" and isinstance(result.info, dict):
            payload.update(result.info)
        elif result.state == "SUCCESS" and isinstance(result.result, dict):
            payload.update(result.result)
        elif result.state == "FAILURE":
            payload["message"] = "A importação falhou. Tente outro link ou cadastre os itens manualmente."
        return Response(payload)


class AIPreviewView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        question = request.data.get("question")
        if not isinstance(question, str) or not 3 <= len(question.strip()) <= 1000:
            raise ValidationError({"question": "Informe uma pergunta entre 3 e 1000 caracteres."})
        unit = resolve_unit(company, request.data.get("business_unit_id"))
        chunks = retrieve_context(company.pk, question.strip(), business_unit_id=unit.pk)
        answer = answer_with_rag(
            company.pk, question.strip(), context_chunks=chunks, business_unit_id=unit.pk,
            usage_purpose="ai_preview",
        )
        return Response({
            "answer": answer,
            "sources": [
                {"document_id": chunk.document_id,
                 "document_name": Path(chunk.document.file.name).name,
                 "distance": round(float(chunk.distance), 4),
                 "excerpt": chunk.content[:200]}
                for chunk in chunks
            ],
            "insufficient_context": not bool(chunks),
            "sent_to_whatsapp": False,
        })


class AIUsageSummaryView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        if not (request.user.is_superuser or request.user.is_staff):
            raise PermissionDenied("Consumo de IA disponível apenas ao administrador do sistema.")
        days = request.query_params.get("days", "30")
        if days not in {"7", "30", "90"}:
            raise ValidationError({"days": "Escolha 7, 30 ou 90 dias."})
        queryset = AIUsageEvent.objects.filter(
            company=company, created_at__gte=timezone.now() - timedelta(days=int(days)),
        )
        summary = queryset.aggregate(
            calls=Count("pk"), input_tokens=Sum("input_tokens"),
            output_tokens=Sum("output_tokens"), total_tokens=Sum("total_tokens"),
            estimated_cost_usd=Sum("estimated_cost_usd"),
        )
        return Response({
            "days": int(days), "calls": summary["calls"],
            "input_tokens": summary["input_tokens"] or 0,
            "output_tokens": summary["output_tokens"] or 0,
            "total_tokens": summary["total_tokens"] or 0,
            "estimated_cost_usd": f"{summary['estimated_cost_usd'] or 0:.8f}",
            "by_purpose": list(queryset.values("purpose").annotate(
                calls=Count("pk"), total_tokens=Sum("total_tokens"),
                estimated_cost_usd=Sum("estimated_cost_usd"),
            ).order_by("purpose")),
        })

class MembershipListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get_throttles(self):
        if self.request.method == "POST":
            self.throttle_scope = "team_invite"
            return [ScopedRateThrottle()]
        return []

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        memberships = Membership.objects.filter(company=company).select_related("user").order_by("id")
        return Response(MembershipSerializer(memberships, many=True).data)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        role = request.data.get("role", Membership.Role.AGENT)
        if role not in Membership.Role.values:
            raise ValidationError({"role": "Papel inválido."})
        if role == Membership.Role.OWNER and not request.user.is_superuser:
            raise PermissionDenied("Somente um superusuário pode conceder o papel de owner.")
        user_id = request.data.get("user_id")
        email = request.data.get("email")
        username = request.data.get("username")
        if not (user_id or email or username):
            raise ValidationError({"user_id": "Informe o e-mail do funcionário ou um usuário existente."})
        if email:
            email = str(email).strip().lower()
            try:
                validate_email(email)
            except DjangoValidationError:
                raise ValidationError({"email": "Informe um e-mail válido."})
            if len(email) > 254:
                raise ValidationError({"email": "E-mail muito longo."})
        with transaction.atomic():
            if email and connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [email])
            if user_id:
                member_user = generics.get_object_or_404(User, pk=user_id)
            elif email:
                matches = list(User.objects.select_for_update().filter(email__iexact=email).order_by("pk")[:2])
                if len(matches) > 1:
                    raise ValidationError({"email": "Há mais de uma conta com este e-mail. Contate o suporte."})
                member_user = matches[0] if matches else None
                if member_user is None:
                    preferred_username = email if len(email) <= 150 and not User.objects.filter(username__iexact=email).exists() else f"staff_{uuid.uuid4().hex}"
                    member_user = User.objects.create_user(username=preferred_username, email=email, password=None, is_active=False)
            else:
                member_user = User.objects.filter(username__iexact=str(username).strip()).first()
            if member_user is None:
                raise ValidationError({"user_id": "Conta não encontrada. Para convidar alguém novo, informe o e-mail."})
            if not member_user.is_active and (not member_user.email or member_user.has_usable_password()):
                raise ValidationError({"email": "Esta conta ainda não pode aceitar convites. Contate o suporte."})
            membership, created = Membership.objects.get_or_create(
                company=company, user=member_user, defaults={"role": role},
            )
            if not created and member_user.is_active:
                raise ValidationError({"user_id": "Este usuário já é membro da empresa."})
            if not member_user.is_active:
                if not settings.EMAIL_HOST_USER or not settings.EMAIL_HOST_PASSWORD or not settings.GESTTECH_PUBLIC_URL.startswith("https://"):
                    raise ValidationError({"email": "Convites por e-mail indisponíveis no momento."})
                queue_team_invite(membership.pk)
        return Response({**MembershipSerializer(membership).data, "invited": not member_user.is_active}, status=status.HTTP_201_CREATED)


class MembershipDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def patch(self, request, company_id, membership_id):
        company, _ = _company_for_request(request, company_id, "admin")
        membership = generics.get_object_or_404(
            Membership.objects.select_related("user"), company=company, pk=membership_id
        )
        if membership.role == Membership.Role.OWNER and not request.user.is_superuser:
            raise PermissionDenied("O papel de owner não pode ser alterado.")
        if "user" in request.data or "user_id" in request.data:
            raise ValidationError({"user": "O membro associado não pode ser alterado."})
        serializer = MembershipSerializer(membership, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get("role") == Membership.Role.OWNER and not request.user.is_superuser:
            raise PermissionDenied("Somente um superusuário pode conceder o papel de owner.")
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, company_id, membership_id):
        company, _ = _company_for_request(request, company_id, "admin")
        membership = generics.get_object_or_404(Membership, company=company, pk=membership_id)
        if membership.role == Membership.Role.OWNER:
            raise PermissionDenied("O papel de owner não pode ser removido por esta operação.")
        membership.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _unread_human_messages(company, user):
    cursor = ConversationReadState.objects.filter(
        conversation_id=OuterRef("conversation_id"), user=user,
    ).values("last_read_message_id")[:1]
    return Message.objects.filter(
        company=company, direction=Message.Direction.INBOUND,
        conversation__ai_paused=True,
    ).exclude(conversation__status=Conversation.Status.CLOSED).filter(
        Q(conversation__ai_paused_at__isnull=True)
        | Q(created_at__gte=F("conversation__ai_paused_at"))
    ).annotate(read_cursor=Coalesce(Subquery(cursor), Value(0))).filter(pk__gt=F("read_cursor"))


class NotificationSummaryView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        pending = Order.objects.filter(company=company, status=Order.Status.PENDING)
        latest = pending.select_related("conversation__contact").order_by("-created_at", "-pk").first()
        unread = _unread_human_messages(company, request.user)
        return Response({
            "pending_orders": pending.count(),
            "latest_pending_order": {
                "id": str(latest.pk),
                "customer_name": latest.conversation.contact.name or latest.conversation.contact.phone or "Cliente",
                "created_at": latest.created_at,
            } if latest else None,
            "unread_messages": unread.count(),
            "unread_conversations": unread.values("conversation_id").distinct().count(),
        })


class DashboardView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        conversations = Conversation.objects.filter(company=company)
        messages = Message.objects.filter(company=company)
        unit_id = request.query_params.get("business_unit_id")
        if unit_id:
            unit = resolve_unit(company, unit_id, active=False)
            conversations = conversations.filter(business_unit=unit)
            messages = messages.filter(conversation__business_unit=unit)
        recent = conversations.select_related("contact", "assigned_to").order_by("-last_message_at", "-created_at")[:8]
        docs = KnowledgeDocument.objects.filter(company=company)
        if unit_id:
            docs = docs.filter(knowledge_base__business_unit=unit)
        follow_ups = conversations.filter(
            opportunity_status=Conversation.OpportunityStatus.OPEN,
            lead_temperature__in=(Conversation.LeadTemperature.HOT, Conversation.LeadTemperature.WARM),
            next_follow_up_at__lte=timezone.now(),
        ).exclude(status=Conversation.Status.CLOSED)
        local_zone = ZoneInfo("America/Sao_Paulo")
        today = timezone.now().astimezone(local_zone).date()
        today_start = timezone.make_aware(datetime.combine(today, time.min), local_zone)
        attempts_today = FollowUpAttempt.objects.filter(company=company, created_at__gte=today_start)
        if unit_id:
            attempts_today = attempts_today.filter(conversation__business_unit=unit)
        sent_today = attempts_today.filter(status=FollowUpAttempt.Status.SENT)
        recent_attempts = attempts_today.select_related("conversation__contact", "outbound_message").order_by("-created_at", "-pk")[:20]
        failed_messages = messages.filter(
            direction=Message.Direction.OUTBOUND, status=Message.Status.FAILED,
        ).select_related("conversation__contact").order_by("-created_at")
        failed_ai = messages.filter(
            direction=Message.Direction.INBOUND, ai_status=Message.AIStatus.FAILED,
        ).select_related("conversation__contact").order_by("-created_at")
        attention_orders = Order.objects.filter(company=company).filter(
            Q(status=Order.Status.PENDING) |
            Q(customer_notice_status__in=[
                Order.CustomerNoticeStatus.BLOCKED, Order.CustomerNoticeStatus.FAILED,
                Order.CustomerNoticeStatus.UNKNOWN,
            ])
        )
        if unit_id:
            attention_orders = attention_orders.filter(business_unit=unit)
        return Response(
            {
                "total_conversations": conversations.count(),
                "open_conversations": conversations.exclude(status=Conversation.Status.CLOSED).count(),
                "human_conversations": conversations.filter(ai_paused=True).exclude(
                    status=Conversation.Status.CLOSED
                ).count(),
                "ai_conversations": messages.filter(
                    direction=Message.Direction.INBOUND,
                    ai_status=Message.AIStatus.COMPLETED,
                ).values("conversation_id").distinct().count(),
                "inbound_messages": messages.filter(direction=Message.Direction.INBOUND).count(),
                "outbound_messages": messages.filter(direction=Message.Direction.OUTBOUND).count(),
                "documents_processing": docs.filter(
                    status__in=(KnowledgeDocument.Status.PENDING, KnowledgeDocument.Status.PROCESSING)
                ).count(),
                "documents_failed": docs.filter(status=KnowledgeDocument.Status.FAILED).count(),
                "failed_outbound_messages": failed_messages.count(),
                "failed_ai_messages": failed_ai.count(),
                "orders_needing_attention": attention_orders.count(),
                "operational_alerts": [
                    {"kind": "outbound_failed", "conversation_id": item.conversation_id,
                     "contact_name": item.conversation.contact.name or item.conversation.contact.phone or "Contato"}
                    for item in failed_messages[:5]
                ] + [
                    {"kind": "ai_failed", "conversation_id": item.conversation_id,
                     "contact_name": item.conversation.contact.name or item.conversation.contact.phone or "Contato"}
                    for item in failed_ai[:5]
                ],
                "hot_leads": conversations.filter(
                    lead_temperature=Conversation.LeadTemperature.HOT,
                    opportunity_status=Conversation.OpportunityStatus.OPEN,
                ).count(),
                "warm_leads": conversations.filter(
                    lead_temperature=Conversation.LeadTemperature.WARM,
                    opportunity_status=Conversation.OpportunityStatus.OPEN,
                ).count(),
                "follow_ups_due": follow_ups.count(),
                "follow_up_conversations": ConversationSerializer(
                    follow_ups.select_related("contact", "assigned_to", "whatsapp_number")
                    .order_by("next_follow_up_at")[:8], many=True
                ).data,
                "warm_follow_up_enabled": company.warm_follow_up_enabled,
                "warm_follow_up_contacts_today": sent_today.values("conversation__contact_id").distinct().count(),
                "warm_follow_up_delivered_today": sent_today.filter(outbound_message__status__in=(Message.Status.DELIVERED, Message.Status.READ)).count(),
                "warm_follow_up_replied_today": sent_today.filter(responded_at__isnull=False).count(),
                "warm_follow_up_optouts_today": sent_today.filter(conversation__contact__follow_up_opted_out_at__gte=today_start).count(),
                "warm_follow_up_failed_today": attempts_today.filter(status=FollowUpAttempt.Status.FAILED).count()
                + sent_today.filter(outbound_message__status=Message.Status.FAILED).count(),
                "warm_follow_up_unknown_today": attempts_today.filter(status=FollowUpAttempt.Status.UNKNOWN).count(),
                "warm_follow_up_attempts": [
                    {
                        "id": item.pk,
                        "conversation_id": item.conversation_id,
                        "contact_name": item.conversation.contact.name or item.conversation.contact.phone or "Contato",
                        "reason": item.reason,
                        "status": "opted_out" if item.sent_at and item.conversation.contact.follow_up_opted_out_at and item.conversation.contact.follow_up_opted_out_at >= item.sent_at else "replied" if item.responded_at else item.outbound_message.status if item.status == FollowUpAttempt.Status.SENT and item.outbound_message else item.status,
                        "created_at": item.created_at,
                    }
                    for item in recent_attempts
                ],
                "recent_conversations": ConversationSerializer(recent, many=True).data,
            }
        )


class CompanyModelListCreateView(APIView):
    permission_classes = (IsAuthenticated,)
    model = None
    serializer_class = None
    minimum_role = "agent"
    filter_fields = ()
    search_fields = ()

    def get_queryset(self, request, company):
        queryset = self.model.objects.filter(company=company).order_by("pk")
        if request.query_params.get("business_unit_id") and any(field.name == "business_unit" for field in self.model._meta.fields):
            unit = resolve_unit(company, request.query_params["business_unit_id"], active=False)
            queryset = queryset.filter(business_unit=unit)
        for field in self.filter_fields:
            value = request.query_params.get(field)
            if value not in (None, ""):
                queryset = queryset.filter(**{field: value})
        search = request.query_params.get("search", "").strip()
        if search and self.search_fields:
            query = Q()
            for field in self.search_fields:
                query |= Q(**{f"{field}__icontains": search})
            queryset = queryset.filter(query)
        return queryset

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, self.minimum_role)
        queryset = self.get_queryset(request, company)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(self.serializer_class(page, many=True).data)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, self.minimum_role)
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(company=company)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class CompanyModelDetailView(APIView):
    permission_classes = (IsAuthenticated,)
    model = None
    serializer_class = None
    minimum_role = "agent"

    def get_object(self, request, company_id, object_id):
        company, _ = _company_for_request(request, company_id, self.minimum_role)
        return company, generics.get_object_or_404(self.model, company=company, pk=object_id)

    def get(self, request, company_id, object_id):
        _, obj = self.get_object(request, company_id, object_id)
        return Response(self.serializer_class(obj).data)

    def patch(self, request, company_id, object_id):
        _, obj = self.get_object(request, company_id, object_id)
        serializer = self.serializer_class(obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, company_id, object_id):
        _, obj = self.get_object(request, company_id, object_id)
        try:
            obj.delete()
        except DjangoValidationError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        except IntegrityError as exc:
            raise ValidationError({"detail": "O registro ainda está relacionado a outros dados."}) from exc
        return Response(status=status.HTTP_204_NO_CONTENT)


class WhatsAppNumberListView(CompanyModelListCreateView):
    model = WhatsAppNumber
    serializer_class = WhatsAppNumberSerializer
    minimum_role = "admin"

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = self.get_queryset(request, company)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(self.serializer_class(page, many=True).data)

    def post(self, request, company_id):
        _company_for_request(request, company_id, "admin")
        with transaction.atomic():
            company = Company.objects.select_for_update().get(pk=company_id)
            unit = resolve_unit(company, request.data.get("business_unit_id"))
            assert_number_capacity(company, unit=unit)
            serializer = self.serializer_class(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(company=company, business_unit=unit)
            return Response(serializer.data, status=status.HTTP_201_CREATED)


class WhatsAppNumberDetailView(CompanyModelDetailView):
    model = WhatsAppNumber
    serializer_class = WhatsAppNumberSerializer
    minimum_role = "admin"

    def patch(self, request, company_id, object_id):
        _company_for_request(request, company_id, "admin")
        with transaction.atomic():
            company = Company.objects.select_for_update().get(pk=company_id)
            number = WhatsAppNumber.objects.select_for_update().filter(company=company, pk=object_id).first()
            if number and request.data.get("is_active") is True:
                unit = resolve_unit(company, request.data.get("business_unit_id") or number.business_unit_id)
                assert_number_capacity(company, unit=unit, existing_number=number)
            return super().patch(request, company_id, object_id)

    def delete(self, request, company_id, object_id):
        _, number = self.get_object(request, company_id, object_id)
        if number.connection_mode != "manual":
            raise ValidationError({"detail": "Use Desconectar para preservar o histórico deste número."})
        return super().delete(request, company_id, object_id)


class EmbeddedSignupConfigView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        required = (
            "META_APP_ID", "META_EMBEDDED_SIGNUP_CONFIG_ID",
            "WHATSAPP_TOKEN_ENCRYPTION_KEY", "WHATSAPP_APP_SECRET",
        )
        missing = [name for name in required if not getattr(settings, name)]
        if missing:
            raise ValidationError({"detail": f"Embedded Signup sem configuração no servidor: {', '.join(missing)}."})
        EmbeddedSignupAttempt.objects.filter(expires_at__lt=timezone.now() - timedelta(days=1)).delete()
        attempt = EmbeddedSignupAttempt.objects.create(
            company=company, user=request.user, expires_at=timezone.now() + timedelta(minutes=40),
        )
        response = Response({
            "app_id": settings.META_APP_ID,
            "config_id": settings.META_EMBEDDED_SIGNUP_CONFIG_ID,
            "api_version": settings.WHATSAPP_API_VERSION,
            "feature_type": "whatsapp_business_app_onboarding",
            "session_info_version": "3",
            "signup_version": "v4",
            "state": str(attempt.pk),
        })
        response["Cache-Control"] = "no-store"
        return response


class EmbeddedSignupCompleteView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        unit = resolve_unit(company, request.data.get("business_unit_id"))
        code = str(request.data.get("code", "")).strip()
        waba_id = str(request.data.get("waba_id", "")).strip()
        phone_number_id = str(request.data.get("phone_number_id", "")).strip()
        existing_hint = WhatsAppNumber.objects.filter(company=company, phone_number_id=phone_number_id).first() if phone_number_id else None
        if phone_number_id:
            assert_number_capacity(company, unit=unit, existing_number=existing_hint)
        event = str(request.data.get("event", "")).strip()
        coexistence = event == "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING"
        if event not in {"FINISH", "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING"}:
            raise ValidationError({"detail": "A Meta não confirmou a conexão."})
        if not code or len(code) > 2048 or not waba_id or (not coexistence and not phone_number_id):
            raise ValidationError({"detail": "A Meta não retornou todos os dados da conexão."})
        if not coexistence and request.data.get("standard_migration_consent") is not True:
            raise ValidationError({"detail": "Confirme os riscos da conexão normal antes de continuar."})
        try:
            attempt_id = uuid.UUID(str(request.data.get("state", "")))
        except (ValueError, TypeError):
            raise ValidationError({"detail": "Sessão de conexão inválida. Inicie novamente."})
        with transaction.atomic():
            attempt = EmbeddedSignupAttempt.objects.select_for_update().filter(pk=attempt_id).first()
            if (attempt is None or attempt.company_id != company.pk or attempt.user_id != request.user.pk
                    or attempt.consumed_at or attempt.expires_at <= timezone.now()):
                raise ValidationError({"detail": "Sessão de conexão expirada ou já utilizada. Inicie novamente."})
            attempt.consumed_at = timezone.now()
            if not coexistence:
                attempt.standard_migration_consent_at = attempt.consumed_at
            attempt.save(update_fields=["consumed_at", "standard_migration_consent_at"])
        try:
            token = exchange_embedded_signup_code(code)
            account, phone = verify_embedded_signup_assets(token, waba_id, phone_number_id, coexistence)
            phone_number_id = str(phone["id"])
            if WhatsAppBusinessAccount.objects.filter(business_account_id=waba_id).exclude(company=company).exists():
                raise ValueError("Esta conta WhatsApp já está associada a outra empresa.")
            if WhatsAppNumber.objects.filter(business_account_id=waba_id).exclude(company=company).exists():
                raise ValueError("Esta conta WhatsApp já está associada a outra empresa.")
            if WhatsAppNumber.objects.filter(phone_number_id=phone_number_id).exclude(company=company).exists():
                raise ValueError("Este número já está associado a outra empresa.")
            encrypted_token = encrypt_access_token(token)
            if not coexistence:
                register_cloud_api_number(token, phone_number_id)
            subscribe_app_to_waba(token, waba_id)
        except (MetaConfigurationError, ValueError) as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        except Exception as exc:
            logger.warning("Falha no Embedded Signup; company_id=%s", company.pk)
            raise ValidationError({
                "detail": "A Meta não concluiu a conexão. Verifique a elegibilidade e tente novamente."
            }) from exc
        try:
            with transaction.atomic():
                company = Company.objects.select_for_update().get(pk=company.pk)
                existing_for_capacity = WhatsAppNumber.objects.filter(phone_number_id=phone_number_id, company=company).first()
                assert_number_capacity(company, unit=unit, existing_number=existing_for_capacity)
                account_record, _ = WhatsAppBusinessAccount.objects.get_or_create(
                    business_account_id=waba_id,
                    defaults={"company": company, "name": str(account.get("name", ""))[:160]},
                )
                if account_record.company_id != company.pk:
                    raise ValidationError({"detail": "Esta conta WhatsApp já está associada a outra empresa."})
                number = WhatsAppNumber.objects.select_for_update().filter(phone_number_id=phone_number_id).first()
                if number and number.company_id != company.pk:
                    raise ValidationError({"detail": "Este número já está associado a outra empresa."})
                if number is None:
                    number = WhatsAppNumber(company=company, phone_number_id=phone_number_id)
                number.display_phone_number = str(phone.get("display_phone_number", ""))
                number.business_account_id = waba_id
                number.business_account_name = str(account.get("name", ""))[:160]
                number.access_token_encrypted = encrypted_token
                number.connection_mode = "coexistence" if coexistence else "cloud_api"
                number.connected_at = timezone.now()
                number.connection_error = ""
                number.connection_state = "syncing" if coexistence else "connected"
                number.is_active = True
                number.business_unit = unit
                if coexistence:
                    number.ai_enabled = False
                number.save()
        except IntegrityError as exc:
            raise ValidationError({"detail": "Este número já está em conexão. Tente novamente."}) from exc
        if coexistence and number.history_sync_requested_at is None:
            # Ambas as operações são de uso único na Meta. Não repetir automaticamente após resultado ambíguo.
            number.history_sync_requested_at = timezone.now()
            number.save(update_fields=["history_sync_requested_at"])
            try:
                number.contacts_sync_request_id = request_coexistence_sync(token, phone_number_id, "smb_app_state_sync")
                number.save(update_fields=["contacts_sync_request_id"])
                number.history_sync_request_id = request_coexistence_sync(token, phone_number_id, "history")
                number.save(update_fields=["history_sync_request_id"])
            except Exception:
                logger.warning("Sincronização de coexistência não confirmada; number_id=%s", number.pk)
                number.connection_state = "sync_failed"
                number.connection_error = "Sincronização não confirmada pela Meta. Solicite suporte antes de tentar novamente."
                number.save(update_fields=["connection_state", "connection_error"])
        return Response(WhatsAppNumberSerializer(number).data, status=status.HTTP_201_CREATED)


class WhatsAppDisconnectView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, object_id):
        company, _ = _company_for_request(request, company_id, "admin")
        number = WhatsAppNumber.objects.filter(company=company, pk=object_id).first()
        if number is None:
            raise NotFound()
        if number.connection_mode == "manual":
            raise ValidationError({"detail": "Use o controle de atividade para números manuais."})
        number.is_active = False
        number.ai_enabled = False
        number.access_token_encrypted = ""
        number.connection_state = "disconnected"
        number.connection_error = ""
        number.save(update_fields=["is_active", "ai_enabled", "access_token_encrypted", "connection_state", "connection_error"])
        return Response(WhatsAppNumberSerializer(number).data)


class OrderListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = Order.objects.filter(company=company).select_related(
            "conversation__contact", "approved_by", "merchant_checkout__connection"
        ).order_by("-created_at")
        if request.query_params.get("business_unit_id"):
            unit = resolve_unit(company, request.query_params["business_unit_id"], active=False)
            queryset = queryset.filter(business_unit=unit)
        order_status = request.query_params.get("status")
        if order_status:
            queryset = queryset.filter(status=order_status)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(OrderSerializer(page, many=True).data)


class OrderDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, order_id):
        company, _ = _company_for_request(request, company_id)
        order = generics.get_object_or_404(
            Order.objects.select_related("conversation__contact"), company=company, pk=order_id,
        )
        return Response(OrderSerializer(order).data)

    def patch(self, request, company_id, order_id):
        company, _ = _company_for_request(request, company_id, "admin")
        if not isinstance(request.data, dict):
            raise ValidationError({"detail": "Dados inválidos."})
        if "items" in request.data:
            allowed = {"items", "discount_amount", "surcharge_amount", "shipping_amount", "payment_provider", "payment_method", "installments", "payment_expires_at", "commercial_notes"}
            if set(request.data) - allowed:
                raise ValidationError({"detail": "Campos não permitidos."})
            with transaction.atomic():
                order = generics.get_object_or_404(Order.objects.select_for_update().select_related("conversation"), company=company, pk=order_id)
                editable_approved = (
                    order.status == Order.Status.APPROVED
                    and (
                        order.payment_expires_at is not None and order.payment_expires_at <= timezone.now()
                        or hasattr(order, "merchant_checkout")
                        and order.merchant_checkout.state in {MerchantCheckout.State.EXPIRED, MerchantCheckout.State.CANCELLED}
                    )
                )
                if order.status != Order.Status.PENDING and not editable_approved:
                    raise ValidationError({"detail": "Pedidos aprovados só podem ser editados após o checkout expirar ou ser cancelado."})
                lines, subtotal = prepare_lines(order, request.data["items"])
                discount = decimal_value(request.data.get("discount_amount", order.discount_amount), "discount_amount")
                surcharge = decimal_value(request.data.get("surcharge_amount", order.surcharge_amount), "surcharge_amount")
                shipping = decimal_value(request.data.get("shipping_amount", order.shipping_amount), "shipping_amount")
                if discount > subtotal:
                    raise ValidationError({"discount_amount": "Desconto excede o subtotal."})
                total = subtotal - discount + surcharge + shipping
                if total <= 0 or total > 9999999999:
                    raise ValidationError({"total": "Total inválido."})
                provider = request.data.get("payment_provider", order.payment_provider)
                method = request.data.get("payment_method", order.payment_method)
                try:
                    installments = int(request.data.get("installments", order.installments))
                except (TypeError, ValueError):
                    raise ValidationError({"installments": "Quantidade inválida."}) from None
                if provider not in {"", "asaas", "mercado_pago"} or method not in {"", "pix", "credit_card"}:
                    raise ValidationError({"payment_method": "Provedor ou forma de pagamento inválidos."})
                if provider == "asaas" and not settings.MERCHANT_ASAAS_ENABLED:
                    raise ValidationError({"payment_provider": "Integração comercial Asaas ainda indisponível."})
                if not 1 <= installments <= 12 or (method != "credit_card" and installments != 1):
                    raise ValidationError({"installments": "Parcelamento inválido para a forma de pagamento."})
                expiration = order.payment_expires_at
                if "payment_expires_at" in request.data:
                    raw_expiration = request.data["payment_expires_at"]
                    expiration = parse_datetime(raw_expiration) if isinstance(raw_expiration, str) and raw_expiration else None
                    if raw_expiration and (expiration is None or timezone.is_naive(expiration)
                                           or not timezone.now() < expiration <= timezone.now() + timedelta(days=30)):
                        raise ValidationError({"payment_expires_at": "Escolha uma data futura em até 30 dias."})
                if provider == "asaas" and expiration and not timezone.now() + timedelta(minutes=15) <= expiration <= timezone.now() + timedelta(hours=24):
                    raise ValidationError({"payment_expires_at": "No Asaas, escolha validade entre 15 minutos e 24 horas."})
                order.items, order.subtotal, order.discount_amount = lines, subtotal, discount
                order.surcharge_amount, order.shipping_amount, order.total = surcharge, shipping, total
                order.payment_provider, order.payment_method, order.installments = provider, method, installments
                order.payment_expires_at = expiration
                order.commercial_notes = str(request.data.get("commercial_notes", order.commercial_notes))[:2000]
                order.save(update_fields=("items", "subtotal", "discount_amount", "surcharge_amount", "shipping_amount", "total", "payment_provider", "payment_method", "installments", "payment_expires_at", "commercial_notes", "updated_at"))
                if editable_approved:
                    MerchantCheckout.objects.filter(order=order).update(
                        state=MerchantCheckout.State.EXPIRED,
                        public_token=uuid.uuid4(),
                        provider_reference="", provider_url="", payment_id="", paid_at=None,
                    )
            return Response(OrderSerializer(order).data)
        if set(request.data) != {"catalog_item_id"}:
            raise ValidationError({"catalog_item_id": "Selecione um item do catálogo."})
        try:
            item_id = uuid.UUID(str(request.data["catalog_item_id"]))
        except (TypeError, ValueError):
            raise ValidationError({"catalog_item_id": "Identificador inválido."})
        with transaction.atomic():
            order = generics.get_object_or_404(
                Order.objects.select_for_update().select_related("conversation__contact"),
                company=company, pk=order_id,
            )
            if order.status != Order.Status.PENDING:
                raise ValidationError({"detail": "Este pedido já foi decidido."})
            if len(order.items) > 1:
                raise ValidationError({"detail": "Este pedido tem vários itens; revise cada item na conversa."})
            unit = resolve_unit(company, order.business_unit_id or order.conversation.business_unit_id)
            item = CatalogItem.objects.filter(
                pk=item_id, company=company, business_unit=unit, is_active=True,
            ).first()
            if item is None:
                raise ValidationError({"catalog_item_id": "Item não disponível nesta empresa e unidade."})
            quantity = str(order.items[0].get("quantity") or "")[:100] if order.items and isinstance(order.items[0], dict) else ""
            previous = order.items[0] if order.items and isinstance(order.items[0], dict) else {}
            order.items = [{"catalog_item_id": str(item.pk), "name": item.name, "kind": item.kind,
                            "quantity": quantity, "unit_price": None, "reviewed": False,
                            "evidence_message_id": previous.get("evidence_message_id"),
                            "evidence_text": previous.get("evidence_text", ""), "source": previous.get("source", "human")}]
            order.business_unit = unit
            order.total = None
            order.subtotal = None
            order.save(update_fields=("items", "business_unit", "subtotal", "total", "updated_at"))
        return Response(OrderSerializer(order).data)


def _definitive_whatsapp_failure(exc):
    """Only a client-side rejection proves that Meta did not accept the send."""
    return isinstance(exc, ValueError) or (
        isinstance(exc, httpx.HTTPStatusError)
        and 400 <= exc.response.status_code < 500
    )


def _send_order_decision_notice(order):
    """A persisted attempt makes ambiguous Meta outcomes visible, never auto-retried."""
    with transaction.atomic():
        order = Order.objects.select_for_update().select_related(
            "conversation__contact", "conversation__whatsapp_number",
        ).get(pk=order.pk)
        if order.customer_notice_status == Order.CustomerNoticeStatus.SENT:
            return order
        if order.customer_notice_status in {
            Order.CustomerNoticeStatus.SENDING, Order.CustomerNoticeStatus.UNKNOWN,
        }:
            return order
        window_open, _ = customer_service_window(order.conversation)
        if not window_open:
            order.customer_notice_status = Order.CustomerNoticeStatus.BLOCKED
            order.customer_notice_error = "Janela de 24 horas encerrada; aguarde resposta ou use template aprovado."
            order.save(update_fields=("customer_notice_status", "customer_notice_error", "updated_at"))
            return order
        text = (
            f"Seu pedido {order.pk} foi aprovado e está confirmado pela nossa equipe."
            if order.status == Order.Status.APPROVED else
            "Oi! Conferimos o que você pediu, mas não conseguimos atender essa solicitação. "
            "Se quiser, podemos ajudar a encontrar outra opção."
        )
        outgoing, _ = Message.objects.get_or_create(
            idempotency_key=f"order-decision:{order.pk}",
            defaults={
                "company": order.company, "conversation": order.conversation,
                "external_id": f"order-pending:{order.pk}",
                "direction": Message.Direction.OUTBOUND,
                "message_type": "text", "text": text, "status": Message.Status.PENDING,
            },
        )
        if outgoing.status in {Message.Status.SENT, Message.Status.DELIVERED, Message.Status.READ}:
            order.customer_notice_status = Order.CustomerNoticeStatus.SENT
            order.customer_notice_error = ""
            order.customer_notice_sent_at = outgoing.sent_at
            order.save(update_fields=("customer_notice_status", "customer_notice_error", "customer_notice_sent_at", "updated_at"))
            return order
        outgoing.text = text
        outgoing.status = Message.Status.PENDING
        outgoing.save(update_fields=("text", "status"))
        order.customer_notice_status = Order.CustomerNoticeStatus.SENDING
        order.customer_notice_error = ""
        order.save(update_fields=("customer_notice_status", "customer_notice_error", "updated_at"))
    try:
        external_id = send_whatsapp_text(
            order.conversation.whatsapp_number, order.conversation.contact.wa_id, text,
        )
    except Exception as exc:
        logger.exception("Falha ao avisar decisão do pedido; order_id=%s", order.pk)
        definitive = _definitive_whatsapp_failure(exc)
        notice_status = (
            Order.CustomerNoticeStatus.FAILED if definitive else Order.CustomerNoticeStatus.UNKNOWN
        )
        Order.objects.filter(pk=order.pk).update(
            customer_notice_status=notice_status,
            customer_notice_error=("Envio rejeitado pela integração WhatsApp." if definitive else
                                   "Resultado incerto. Verifique a conversa antes de tentar novamente."),
        )
        if definitive:
            Message.objects.filter(pk=outgoing.pk).update(status=Message.Status.FAILED)
        return Order.objects.get(pk=order.pk)
    sent_at = timezone.now()
    Message.objects.filter(pk=outgoing.pk).update(
        external_id=external_id, status=Message.Status.SENT, sent_at=sent_at,
    )
    Order.objects.filter(pk=order.pk).update(
        customer_notice_status=Order.CustomerNoticeStatus.SENT,
        customer_notice_error="", customer_notice_sent_at=sent_at,
    )
    Conversation.objects.filter(pk=order.conversation_id).update(last_message_at=sent_at)
    return Order.objects.get(pk=order.pk)


class OrderDecisionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, order_id, action):
        company, _ = _company_for_request(request, company_id, "admin")
        if action == "notify":
            order = generics.get_object_or_404(Order, company=company, pk=order_id)
            if order.status not in {Order.Status.APPROVED, Order.Status.REJECTED}:
                raise ValidationError({"detail": "Decida o pedido antes de avisar o cliente."})
            if order.customer_notice_status in {
                Order.CustomerNoticeStatus.UNKNOWN, Order.CustomerNoticeStatus.SENDING,
            }:
                return Response(
                    {"detail": "Resultado incerto. Verifique a conversa antes de reenviar."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(OrderSerializer(_send_order_decision_notice(order)).data)
        target = {"approve": Order.Status.APPROVED, "reject": Order.Status.REJECTED}.get(action)
        if target is None:
            raise NotFound("Ação não encontrada.")
        with transaction.atomic():
            order = generics.get_object_or_404(
                Order.objects.select_for_update().select_related(
                    "conversation__contact", "conversation__whatsapp_number"
                ), company=company, pk=order_id,
            )
            if order.status != Order.Status.PENDING:
                raise ValidationError({"detail": "Este pedido já foi decidido."})
            if target == Order.Status.APPROVED:
                validate_approved_lines(order)
                if order.total is None or order.total <= 0:
                    raise ValidationError({"total": "Confirme o total do pedido."})
                if not order.payment_provider or not order.payment_method:
                    raise ValidationError({"payment_method": "Configure a forma de pagamento."})
            previous = order.status
            order.status = target
            order.approved_by = request.user
            order.decided_at = timezone.now()
            order.customer_notice_status = Order.CustomerNoticeStatus.NOT_SENT
            order.save(update_fields=("status", "approved_by", "decided_at", "customer_notice_status", "updated_at"))
            OrderStatusEvent.objects.create(
                order=order, company=company, actor=request.user,
                previous_status=previous, new_status=target,
            )
        if target == Order.Status.REJECTED:
            return Response(OrderSerializer(_send_order_decision_notice(order)).data)
        return Response(OrderSerializer(order).data)


class ContactListView(CompanyModelListCreateView):
    model = Contact
    serializer_class = ContactSerializer
    filter_fields = ()
    search_fields = ("name", "phone", "wa_id")

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        serializer = self.serializer_class(
            data=request.data,
            context={"company": company},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(company=company)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ContactDetailView(CompanyModelDetailView):
    model = Contact
    serializer_class = ContactSerializer


class ContactFollowUpConsentView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, contact_id):
        company, _ = _company_for_request(request, company_id, "admin")
        consent = request.data.get("consent")
        if not isinstance(consent, bool):
            raise ValidationError({"consent": "Informe verdadeiro ou falso."})
        source = str(request.data.get("source") or "").strip()
        if consent and not 5 <= len(source) <= 160:
            raise ValidationError({"source": "Descreva onde o cliente autorizou o retorno (5 a 160 caracteres)."})
        with transaction.atomic():
            contact = generics.get_object_or_404(Contact.objects.select_for_update(), company=company, pk=contact_id)
            if consent:
                contact.follow_up_consent_at = timezone.now()
                contact.follow_up_consent_source = source
                contact.follow_up_opted_out_at = None
            else:
                contact.follow_up_consent_at = None
                contact.follow_up_consent_source = ""
                contact.follow_up_opted_out_at = timezone.now()
            contact.save(update_fields=("follow_up_consent_at", "follow_up_consent_source", "follow_up_opted_out_at", "updated_at"))
        return Response(ContactSerializer(contact).data)


class ContactConversationsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, contact_id):
        company, contacts = _company_list(request, company_id, Contact)
        contact = generics.get_object_or_404(contacts, pk=contact_id)
        conversations = Conversation.objects.filter(company=company, contact=contact).order_by("-last_message_at")
        return Response(ConversationSerializer(conversations, many=True).data)


class ConversationListView(CompanyModelListCreateView):
    model = Conversation
    serializer_class = ConversationSerializer
    filter_fields = (
        "status", "assigned_to_id", "whatsapp_number_id", "business_unit_id", "ai_paused", "lead_temperature",
        "opportunity_status",
    )
    search_fields = ("contact__name", "contact__phone", "contact__wa_id")

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(self.get_queryset(request, company), request, view=self)
        ids = [item.pk for item in page]
        counts = {
            row["conversation_id"]: row["total"]
            for row in _unread_human_messages(company, request.user).filter(conversation_id__in=ids)
            .values("conversation_id").annotate(total=Count("pk"))
        }
        return paginator.get_paginated_response(
            self.serializer_class(page, many=True, context={"unread_counts": counts}).data
        )

    def get_queryset(self, request, company):
        queryset = super().get_queryset(request, company)
        if request.query_params.get("status") == "":
            queryset = queryset.exclude(status=Conversation.Status.CLOSED)
        return queryset.select_related("contact", "assigned_to", "whatsapp_number").order_by(
            "-last_message_at", "-created_at"
        )


class ConversationDetailView(CompanyModelDetailView):
    model = Conversation
    serializer_class = ConversationSerializer

    def patch(self, request, company_id, object_id):
        _, conversation = self.get_object(request, company_id, object_id)
        serializer = self.serializer_class(conversation, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if "assigned_to" in serializer.validated_data:
            serializer.validated_data["assigned_to"] = _validated_assignee(
                conversation.company, serializer.validated_data["assigned_to"]
            )
        serializer.save()
        return Response(serializer.data)


class ConversationMessagesView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)

    def get_conversation(self, request, company_id, conversation_id):
        company, _ = _company_for_request(request, company_id)
        return generics.get_object_or_404(
            Conversation.objects.select_related("contact", "whatsapp_number"),
            company=company,
            pk=conversation_id,
        )


    def get(self, request, company_id, conversation_id):
        conversation = self.get_conversation(request, company_id, conversation_id)
        queryset = Message.objects.filter(company=conversation.company, conversation=conversation).annotate(
            display_time=Coalesce("sent_at", "created_at")
        ).order_by("display_time", "pk")
        paginator = ConversationMessagePagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        for message in page:
            if (
                message.source_media_id
                and message.message_type in {"document", "audio"}
                and not message.attachment
                and not message.attachment_error
            ):
                store_inbound_attachment.delay(message.pk)
        return paginator.get_paginated_response(MessageSerializer(page, many=True).data)

    def post(self, request, company_id, conversation_id):
        conversation = self.get_conversation(request, company_id, conversation_id)
        text = request.data.get("text")
        key = request.headers.get("Idempotency-Key", "").strip()
        if not isinstance(text, str) or not text.strip():
            raise ValidationError({"text": "Informe o texto da mensagem."})
        if len(key) > 128:
            raise ValidationError({"Idempotency-Key": "Envie uma chave de idempotência válida (até 128 caracteres)."})
        # Older browsers and non-secure contexts may not expose
        # crypto.randomUUID(). Keep client-provided keys idempotent, but do not
        # prevent a message from being sent when the client cannot create one.
        if not key:
            key = f"server:{uuid.uuid4()}"
        try:
            lock = conversation_ai_lock(conversation.company_id, conversation.pk, blocking_timeout=15)
            acquired = lock.acquire(blocking=True)
        except RedisError:
            logger.exception("Não foi possível obter o lock de atendimento; conversation_id=%s", conversation.pk)
            return Response(
                {"detail": "O atendimento está temporariamente indisponível. Tente novamente."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not acquired:
            return Response(
                {"detail": "A IA está finalizando uma resposta. Tente enviar novamente em alguns segundos."},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with transaction.atomic():
                conversation = generics.get_object_or_404(
                    Conversation.objects.select_for_update().select_related("whatsapp_number", "contact"),
                    company_id=conversation.company_id,
                    pk=conversation.pk,
                )
                if conversation.status == Conversation.Status.CLOSED:
                    raise ValidationError({"detail": "Reabra a conversa antes de enviar mensagens."})
                if not conversation.whatsapp_number.is_active:
                    raise ValidationError({"detail": "O número do WhatsApp está inativo."})
                existing = Message.objects.filter(idempotency_key=key).first()
                if existing:
                    if (existing.company_id != conversation.company_id or
                            existing.conversation_id != conversation.pk or existing.text != text.strip()):
                        raise ValidationError({"Idempotency-Key": "A chave já foi usada com outros dados."})
                    return Response(MessageSerializer(existing).data, status=status.HTTP_200_OK)
                window_open, _ = customer_service_window(conversation)
                if not window_open:
                    return Response(
                        {"detail": "A janela de 24 horas do WhatsApp está fechada. Aguarde uma mensagem do cliente ou use um template aprovado."},
                        status=status.HTTP_409_CONFLICT,
                    )
                try:
                    outgoing, created = Message.objects.get_or_create(
                        idempotency_key=key,
                        defaults={
                            "company": conversation.company,
                            "conversation": conversation,
                            "external_id": f"manual-pending:{uuid.uuid4()}",
                            "direction": Message.Direction.OUTBOUND,
                            "message_type": "text",
                            "text": text.strip(),
                            "status": Message.Status.PENDING,
                        },
                    )
                except IntegrityError:
                    outgoing = generics.get_object_or_404(Message, idempotency_key=key)
                    created = False
                if not created:
                    if (outgoing.company_id != conversation.company_id or
                            outgoing.conversation_id != conversation.pk or outgoing.text != text.strip()):
                        raise ValidationError({"Idempotency-Key": "A chave já foi usada com outros dados."})
                    return Response(MessageSerializer(outgoing).data, status=status.HTTP_200_OK)
                conversation.ai_paused = True
                conversation.ai_paused_at = timezone.now()
                conversation.save(update_fields=("ai_paused", "ai_paused_at"))

            try:
                external_id = send_whatsapp_text(
                    conversation.whatsapp_number, conversation.contact.wa_id, outgoing.text
                )
            except Exception as exc:
                logger.exception("Falha ao enviar mensagem manual; message_id=%s", outgoing.pk)
                definitive = _definitive_whatsapp_failure(exc)
                if definitive:
                    outgoing.status = Message.Status.FAILED
                    outgoing.save(update_fields=("status",))
                return Response(
                    {"detail": ("Envio rejeitado pela integração WhatsApp." if definitive else
                                "Resultado do envio incerto. Consulte a tentativa antes de enviar novamente."),
                     "message": MessageSerializer(outgoing).data},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            outgoing.external_id = external_id
            outgoing.status = Message.Status.SENT
            outgoing.sent_at = timezone.now()
            outgoing.save(update_fields=("external_id", "status", "sent_at"))
            conversation.last_message_at = outgoing.created_at
            conversation.save(update_fields=("last_message_at",))
            analyze_conversation.delay(conversation.pk)
            return Response(MessageSerializer(outgoing).data, status=status.HTTP_201_CREATED)
        finally:
            try:
                lock.release()
            except LockError:
                logger.warning("O lock do atendimento expirou antes da liberação; conversation_id=%s", conversation.pk)


class MessageAttemptView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, conversation_id):
        company, _ = _company_for_request(request, company_id)
        key = str(request.query_params.get("key") or "").strip()
        if not key or len(key) > 128:
            raise ValidationError({"key": "Informe a chave da tentativa."})
        message = generics.get_object_or_404(
            Message, company=company, conversation_id=conversation_id,
            idempotency_key=key, direction=Message.Direction.OUTBOUND,
        )
        return Response(MessageSerializer(message).data)


class ConversationReadView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (JSONParser,)

    def post(self, request, company_id, conversation_id):
        company, _ = _company_for_request(request, company_id)
        message_id = request.data.get("message_id")
        if type(message_id) is not int or message_id <= 0:
            raise ValidationError({"message_id": "Informe uma mensagem recebida válida."})
        with transaction.atomic():
            conversation = generics.get_object_or_404(
                Conversation.objects.select_for_update(), company=company, pk=conversation_id,
            )
            if not conversation.ai_paused or conversation.status == Conversation.Status.CLOSED:
                raise ValidationError({"detail": "A conversa não está em atendimento humano ativo."})
            message = generics.get_object_or_404(
                Message, company=company, conversation=conversation,
                direction=Message.Direction.INBOUND, pk=message_id,
            )
            if conversation.ai_paused_at and message.created_at < conversation.ai_paused_at:
                raise ValidationError({"message_id": "Mensagem anterior ao atendimento humano."})
            state, _ = ConversationReadState.objects.get_or_create(
                conversation=conversation, user=request.user,
            )
            if message.pk > state.last_read_message_id:
                state.last_read_message_id = message.pk
                state.save(update_fields=("last_read_message_id", "updated_at"))
        return Response({"last_read_message_id": state.last_read_message_id})


class ConversationTemplatesView(APIView):
    permission_classes = (IsAuthenticated,)

    def _conversation(self, request, company_id, conversation_id):
        company, _ = _company_for_request(request, company_id)
        return generics.get_object_or_404(
            Conversation.objects.select_related("contact", "whatsapp_number"),
            company=company, pk=conversation_id,
        )

    def get(self, request, company_id, conversation_id):
        conversation = self._conversation(request, company_id, conversation_id)
        try:
            templates = list_static_utility_templates(conversation.whatsapp_number)
        except (httpx.HTTPError, ValueError):
            return Response({"detail": "Não foi possível consultar os templates na Meta."}, status=503)
        return Response({
            "templates": templates,
            "consent_registered": bool(conversation.contact.follow_up_consent_at and
                                       not conversation.contact.follow_up_opted_out_at),
        })

    def post(self, request, company_id, conversation_id):
        conversation = self._conversation(request, company_id, conversation_id)
        key = str(request.headers.get("Idempotency-Key") or "").strip()
        if not key or len(key) > 128:
            raise ValidationError({"Idempotency-Key": "Informe uma chave única de até 128 caracteres."})
        name, language = str(request.data.get("name") or ""), str(request.data.get("language") or "")
        payload = {"template_name": name, "template_language": language}
        existing = Message.objects.filter(idempotency_key=key).first()
        if existing:
            if (existing.company_id != conversation.company_id or
                    existing.conversation_id != conversation.pk or
                    any(existing.raw_payload.get(field) != value for field, value in payload.items())):
                raise ValidationError({"Idempotency-Key": "A chave já foi usada com outros dados."})
            return Response(MessageSerializer(existing).data)
        if not conversation.contact.follow_up_consent_at or conversation.contact.follow_up_opted_out_at:
            raise ValidationError({"detail": "Registre consentimento do contato antes de enviar template."})
        try:
            selected = next((item for item in list_static_utility_templates(conversation.whatsapp_number)
                             if item["name"] == name and item["language"] == language), None)
        except (httpx.HTTPError, ValueError):
            return Response({"detail": "Não foi possível consultar os templates na Meta."}, status=503)
        if selected is None:
            raise ValidationError({"detail": "Template aprovado e sem variáveis não encontrado."})
        with transaction.atomic():
            conversation = Conversation.objects.select_for_update().get(pk=conversation.pk)
            if conversation.status == Conversation.Status.CLOSED:
                raise ValidationError({"detail": "Reabra a conversa antes de enviar template."})
            existing = Message.objects.filter(idempotency_key=key).first()
            if existing:
                if (existing.company_id != conversation.company_id or
                        existing.conversation_id != conversation.pk or
                        any(existing.raw_payload.get(field) != value for field, value in payload.items())):
                    raise ValidationError({"Idempotency-Key": "A chave já foi usada com outros dados."})
                return Response(MessageSerializer(existing).data)
            outgoing = Message.objects.create(
                company_id=conversation.company_id, conversation=conversation,
                external_id=f"template-pending:{uuid.uuid4()}", idempotency_key=key,
                direction=Message.Direction.OUTBOUND, message_type="template",
                text=selected["body"], status=Message.Status.PENDING, raw_payload=payload,
            )
            conversation.ai_paused = True
            conversation.ai_paused_at = timezone.now()
            conversation.save(update_fields=("ai_paused", "ai_paused_at"))
        try:
            external_id = send_whatsapp_template(
                conversation.whatsapp_number, conversation.contact.wa_id, name, language,
            )
        except Exception as exc:
            logger.exception("Falha ao enviar template; message_id=%s", outgoing.pk)
            if _definitive_whatsapp_failure(exc):
                outgoing.status = Message.Status.FAILED
                outgoing.save(update_fields=("status",))
            return Response({"detail": "Não foi possível confirmar o envio do template.",
                             "message": MessageSerializer(outgoing).data}, status=502)
        outgoing.external_id = external_id
        outgoing.status = Message.Status.SENT
        outgoing.sent_at = timezone.now()
        outgoing.save(update_fields=("external_id", "status", "sent_at"))
        Conversation.objects.filter(pk=conversation.pk).update(last_message_at=outgoing.sent_at)
        return Response(MessageSerializer(outgoing).data, status=201)


class MessageAttachmentDownloadView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, conversation_id, message_id):
        company, _ = _company_for_request(request, company_id)
        message = generics.get_object_or_404(
            Message,
            pk=message_id,
            company=company,
            conversation_id=conversation_id,
        )
        if message.attachment:
            return FileResponse(
                message.attachment.open("rb"),
                as_attachment=True,
                filename=message.attachment_name or "anexo",
                content_type=message.attachment_mime_type or "application/octet-stream",
            )
        if message.message_type in {"image", "video"} and message.source_media_id:
            try:
                content, mime_type = download_whatsapp_attachment(
                    message.source_media_id, message.conversation.whatsapp_number,
                )
            except (httpx.HTTPError, ValueError) as exc:
                raise NotFound("A mídia não está disponível para download na Meta.") from exc
            payload = message.raw_payload.get(message.message_type, {})
            filename = Path(str(payload.get("filename") or "")).name if isinstance(payload, dict) else ""
            filename = filename or f"{'foto' if message.message_type == 'image' else 'video'}-{message.pk}.{'jpg' if message.message_type == 'image' else 'mp4'}"
            safe_type = mime_type if mime_type.startswith(("image/", "video/")) else "application/octet-stream"
            return FileResponse(BytesIO(content), as_attachment=True, filename=filename, content_type=safe_type)
        raise NotFound("O anexo ainda não está disponível.")


class FollowUpListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = Conversation.objects.filter(
            company=company,
            opportunity_status=Conversation.OpportunityStatus.OPEN,
            lead_temperature__in=(Conversation.LeadTemperature.HOT, Conversation.LeadTemperature.WARM),
            next_follow_up_at__lte=timezone.now(),
        ).exclude(status=Conversation.Status.CLOSED).select_related(
            "contact", "assigned_to", "whatsapp_number"
        ).order_by("next_follow_up_at", "-purchase_intent_score")
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(ConversationSerializer(page, many=True).data)


class ConversationActionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, conversation_id, action):
        company, _ = _company_for_request(request, company_id)
        conversation = generics.get_object_or_404(Conversation, company=company, pk=conversation_id)
        if action in {"pause-ai", "resume-ai"}:
            with transaction.atomic():
                conversation = Conversation.objects.select_for_update().get(
                    company=company, pk=conversation_id,
                )
                conversation.ai_paused = action == "pause-ai"
                conversation.ai_paused_at = timezone.now() if conversation.ai_paused else None
                conversation.save(update_fields=("ai_paused", "ai_paused_at"))
                if not conversation.ai_paused:
                    # Messages received during human service are context only. Never
                    # replay them when the AI is turned back on.
                    Message.objects.filter(
                        conversation=conversation,
                        direction=Message.Direction.INBOUND,
                        ai_status__in=(Message.AIStatus.QUEUED, Message.AIStatus.PROCESSING),
                    ).update(ai_status=Message.AIStatus.SKIPPED)
        elif action == "assign":
            user_id = request.data.get("user_id")
            user = None if user_id in (None, "") else generics.get_object_or_404(User, pk=user_id)
            conversation.assigned_to = _validated_assignee(company, user)
            conversation.save(update_fields=("assigned_to",))
        elif action in {"close", "reopen"}:
            conversation.status = (
                Conversation.Status.CLOSED if action == "close" else Conversation.Status.OPEN
            )
            conversation.save(update_fields=("status",))
        elif action in {"mark-won", "mark-lost"}:
            conversation.opportunity_status = (
                Conversation.OpportunityStatus.WON
                if action == "mark-won"
                else Conversation.OpportunityStatus.LOST
            )
            conversation.next_follow_up_at = None
            conversation.save(update_fields=("opportunity_status", "next_follow_up_at"))
        elif action == "reopen-opportunity":
            conversation.opportunity_status = Conversation.OpportunityStatus.OPEN
            conversation.next_follow_up_at = timezone.now()
            conversation.save(update_fields=("opportunity_status", "next_follow_up_at"))
        elif action == "complete-follow-up":
            conversation.follow_up_completed_at = timezone.now()
            conversation.next_follow_up_at = None
            conversation.save(update_fields=("follow_up_completed_at", "next_follow_up_at"))
        elif action == "snooze-follow-up":
            try:
                days = int(request.data.get("days", 1))
            except (TypeError, ValueError) as exc:
                raise ValidationError({"days": "Informe um número de dias válido."}) from exc
            if not 1 <= days <= 365:
                raise ValidationError({"days": "O prazo deve estar entre 1 e 365 dias."})
            conversation.next_follow_up_at = timezone.now() + timedelta(days=days)
            conversation.save(update_fields=("next_follow_up_at",))
        elif action == "analyze":
            analyze_conversation.delay(conversation.pk)
        else:
            raise NotFound("Ação não encontrada.")
        return Response(ConversationSerializer(conversation).data)


class KnowledgeBaseListView(CompanyModelListCreateView):
    model = KnowledgeBase
    serializer_class = KnowledgeBaseSerializer
    minimum_role = "admin"

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        unit = resolve_unit(company, request.data.get("business_unit_id"))
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(company=company, business_unit=unit)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class KnowledgeBaseDetailView(CompanyModelDetailView):
    model = KnowledgeBase
    serializer_class = KnowledgeBaseSerializer
    minimum_role = "admin"

    def patch(self, request, company_id, object_id):
        company, base = self.get_object(request, company_id, object_id)
        unit = resolve_unit(company, request.data["business_unit_id"]) if "business_unit_id" in request.data else None
        serializer = self.serializer_class(base, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if unit:
            serializer.save(business_unit=unit)
            BusinessUnitEvent.objects.create(
                company=company, business_unit=unit, actor=request.user,
                kind="knowledge_base_moved", details={"base_id": base.pk},
            )
        else:
            serializer.save()
        return Response(serializer.data)


class KnowledgeDocumentListView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get_base(self, request, company_id, base_id):
        company, _ = _company_for_request(request, company_id, "admin")
        return company, generics.get_object_or_404(KnowledgeBase, company=company, pk=base_id)

    def get(self, request, company_id, base_id):
        company, base = self.get_base(request, company_id, base_id)
        queryset = KnowledgeDocument.objects.filter(company=company, knowledge_base=base)
        doc_status = request.query_params.get("status")
        if doc_status:
            queryset = queryset.filter(status=doc_status)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset.order_by("-created_at"), request, view=self)
        return paginator.get_paginated_response(KnowledgeDocumentSerializer(page, many=True).data)

    def post(self, request, company_id, base_id):
        company, base = self.get_base(request, company_id, base_id)
        uploads = request.FILES.getlist("files")
        if uploads:
            try:
                titles = json.loads(request.data.get("titles", "[]"))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValidationError({"titles": "Envie uma lista de títulos válida."}) from exc
            if titles and (not isinstance(titles, list) or len(titles) != len(uploads)):
                raise ValidationError({"titles": "Envie um título para cada arquivo."})

            serializers = []
            for index, upload in enumerate(uploads):
                payload = {
                    "title": str(titles[index]).strip() if titles else Path(upload.name).stem,
                    "file": upload,
                }
                serializer = KnowledgeDocumentSerializer(
                    data=payload, context={"company_id": company.pk, "knowledge_base": base}
                )
                serializer.is_valid(raise_exception=True)
                serializers.append(serializer)

            with transaction.atomic():
                documents = [serializer.save() for serializer in serializers]
                for document in documents:
                    transaction.on_commit(
                        lambda document_id=document.pk: process_document.delay(document_id)
                    )
            return Response(
                KnowledgeDocumentSerializer(documents, many=True).data,
                status=status.HTTP_201_CREATED,
            )

        serializer = KnowledgeDocumentSerializer(
            data=request.data, context={"company_id": company.pk, "knowledge_base": base}
        )
        serializer.is_valid(raise_exception=True)
        document = serializer.save()
        transaction.on_commit(lambda: process_document.delay(document.pk))
        return Response(KnowledgeDocumentSerializer(document).data, status=status.HTTP_201_CREATED)


class KnowledgeDocumentDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get_document(self, request, company_id, base_id, document_id):
        company, _ = _company_for_request(request, company_id, "admin")
        base = generics.get_object_or_404(KnowledgeBase, company=company, pk=base_id)
        return generics.get_object_or_404(
            KnowledgeDocument, company=company, knowledge_base=base, pk=document_id
        )

    def get(self, request, company_id, base_id, document_id):
        document = self.get_document(request, company_id, base_id, document_id)
        return Response(KnowledgeDocumentSerializer(document).data)

    def delete(self, request, company_id, base_id, document_id):
        document = self.get_document(request, company_id, base_id, document_id)
        document.file.delete(save=False)
        document.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class KnowledgeDocumentReprocessView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, base_id, document_id):
        document = KnowledgeDocumentDetailView().get_document(
            request, company_id, base_id, document_id
        )
        document.status = KnowledgeDocument.Status.PENDING
        document.error = ""
        document.save(update_fields=("status", "error"))
        transaction.on_commit(lambda: process_document.delay(document.pk))
        return Response(KnowledgeDocumentSerializer(document).data, status=status.HTTP_202_ACCEPTED)


class MediaCategoryListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = MediaCategory.objects.filter(company=company).order_by("parent_id", "name")
        return Response(MediaCategorySerializer(queryset, many=True, context={"company": company}).data)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        serializer = MediaCategorySerializer(data=request.data, context={"company": company})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class MediaCategoryDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get_object(self, request, company_id, category_id):
        company, _ = _company_for_request(request, company_id, "admin")
        return company, generics.get_object_or_404(MediaCategory, company=company, pk=category_id)

    def patch(self, request, company_id, category_id):
        company, category = self.get_object(request, company_id, category_id)
        serializer = MediaCategorySerializer(
            category, data=request.data, partial=True, context={"company": company}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, company_id, category_id):
        _, category = self.get_object(request, company_id, category_id)
        if category.children.exists() or category.assets.exists():
            raise ValidationError("Remova ou mova os itens desta categoria antes de excluí-la.")
        category.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MediaAssetListView(APIView):
    permission_classes = (IsAuthenticated,)
    parser_classes = (MultiPartParser, FormParser, JSONParser)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = MediaAsset.objects.filter(company=company).select_related("category")
        if request.query_params.get("exclude_catalog_items", "").lower() in {"1", "true", "yes"}:
            queryset = queryset.exclude(catalog_items__company=company).distinct()
        if request.query_params.get("business_unit_id"):
            unit = resolve_unit(company, request.query_params["business_unit_id"], active=False)
            queryset = queryset.filter(business_unit=unit)
        query = request.query_params.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query) | Q(description__icontains=query)
                | Q(search_text__icontains=query) | Q(product_service__icontains=query)
                | Q(tags__contains=[query]) | Q(keywords__contains=[query])
            )
        if request.query_params.get("category"):
            queryset = queryset.filter(category_id=request.query_params["category"])
        if request.query_params.get("file_type"):
            queryset = queryset.filter(file_type=request.query_params["file_type"])
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset.order_by("-created_at"), request, view=self)
        serializer = MediaAssetSerializer(page, many=True, context={"request": request, "company": company})
        return paginator.get_paginated_response(serializer.data)

    def post(self, request, company_id):
        company, _ = _company_for_request(request, company_id, "admin")
        unit = resolve_unit(company, request.data.get("business_unit_id"))
        uploads = request.FILES.getlist("files")
        if uploads:
            try:
                names = json.loads(request.data.get("names", "[]"))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValidationError({"names": "Envie uma lista de nomes válida."}) from exc
            if names and (not isinstance(names, list) or len(names) != len(uploads)):
                raise ValidationError({"names": "Envie um nome para cada arquivo."})

            serializers = []
            for index, upload in enumerate(uploads):
                payload = request.data.copy()
                payload.pop("files", None)
                payload.pop("names", None)
                payload["file"] = upload
                payload["name"] = (
                    str(names[index]).strip() if names else Path(upload.name).stem
                )
                serializer = MediaAssetSerializer(
                    data=payload, context={"request": request, "company": company}
                )
                serializer.is_valid(raise_exception=True)
                serializers.append(serializer)

            with transaction.atomic():
                assets = [serializer.save(business_unit=unit) for serializer in serializers]
                for asset in assets:
                    transaction.on_commit(
                        lambda asset_id=asset.pk: process_media_asset.delay(asset_id)
                    )
            return Response(
                MediaAssetSerializer(
                    assets, many=True, context={"request": request, "company": company}
                ).data,
                status=status.HTTP_201_CREATED,
            )

        serializer = MediaAssetSerializer(
            data=request.data, context={"request": request, "company": company}
        )
        serializer.is_valid(raise_exception=True)
        asset = serializer.save(business_unit=unit)
        transaction.on_commit(lambda: process_media_asset.delay(asset.pk))
        return Response(
            MediaAssetSerializer(asset, context={"request": request, "company": company}).data,
            status=status.HTTP_201_CREATED,
        )


class MediaAssetDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get_object(self, request, company_id, asset_id, minimum_role="agent"):
        company, _ = _company_for_request(request, company_id, minimum_role)
        return company, generics.get_object_or_404(MediaAsset, company=company, pk=asset_id)

    def get(self, request, company_id, asset_id):
        company, asset = self.get_object(request, company_id, asset_id)
        return Response(MediaAssetSerializer(asset, context={"request": request, "company": company}).data)

    def patch(self, request, company_id, asset_id):
        company, asset = self.get_object(request, company_id, asset_id, "admin")
        unit = resolve_unit(company, request.data["business_unit_id"]) if "business_unit_id" in request.data else None
        serializer = MediaAssetSerializer(
            asset, data=request.data, partial=True, context={"request": request, "company": company}
        )
        serializer.is_valid(raise_exception=True)
        asset = serializer.save(status=MediaAsset.Status.PENDING, error="", **({"business_unit": unit} if unit else {}))
        if unit:
            BusinessUnitEvent.objects.create(
                company=company, business_unit=unit, actor=request.user,
                kind="media_moved", details={"asset_id": str(asset.pk)},
            )
        transaction.on_commit(lambda: process_media_asset.delay(asset.pk))
        return Response(serializer.data)

    def delete(self, request, company_id, asset_id):
        _, asset = self.get_object(request, company_id, asset_id, "admin")
        asset.file.delete(save=False)
        asset.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MediaAssetDownloadView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, asset_id):
        _, asset = MediaAssetDetailView().get_object(request, company_id, asset_id)
        response = FileResponse(asset.file.open("rb"), content_type=asset.mime_type)
        response["Content-Disposition"] = f'inline; filename="{asset.name.replace(chr(34), "")}"'
        response["Cache-Control"] = "private, no-store"
        return response
