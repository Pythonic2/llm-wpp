"""Public booking and company-facing appointment APIs."""
from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .api import _company_for_request
from .billing import company_billing_available
from .models import Appointment, AppointmentSettings, BusinessUnit, CatalogItem, CatalogPurchase, Contact, Order, Sale
from .scheduling import available_slots, create_appointment, settings_timezone


class PublicBookingThrottle(AnonRateThrottle):
    rate = "20/min"


class AppointmentSettingsSerializer(serializers.ModelSerializer):
    business_unit_id = serializers.UUIDField(read_only=True)
    public_token = serializers.UUIDField(read_only=True)

    class Meta:
        model = AppointmentSettings
        fields = (
            "business_unit_id", "public_token", "is_enabled", "timezone_name",
            "opens_at", "closes_at", "slot_interval_minutes", "default_duration_minutes",
            "buffer_minutes", "max_simultaneous", "closed_weekdays", "blocked_dates",
            "require_address", "booking_window_days", "minimum_notice_minutes",
        )

    def validate_timezone_name(self, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise serializers.ValidationError("Escolha um fuso horário IANA válido.") from exc
        return value

    def validate_max_simultaneous(self, value):
        if value not in {*range(1, 6), *range(10, 1001, 5)}:
            raise serializers.ValidationError("Escolha de 1 a 5 ou aumente a capacidade em grupos de 5.")
        return value

    def validate_slot_interval_minutes(self, value):
        if not 5 <= value <= 240:
            raise serializers.ValidationError("Use um intervalo entre 5 e 240 minutos.")
        return value

    def validate_default_duration_minutes(self, value):
        if not 5 <= value <= 1440:
            raise serializers.ValidationError("Use uma duração entre 5 minutos e 24 horas.")
        return value

    def validate_buffer_minutes(self, value):
        if value > 1440:
            raise serializers.ValidationError("O intervalo pode ter no máximo 24 horas.")
        return value

    def validate_booking_window_days(self, value):
        if not 1 <= value <= 365:
            raise serializers.ValidationError("Use uma janela entre 1 e 365 dias.")
        return value

    def validate_minimum_notice_minutes(self, value):
        if value > 10080:
            raise serializers.ValidationError("A antecedência máxima é de 7 dias.")
        return value

    def validate_closed_weekdays(self, value):
        if not isinstance(value, list) or any(type(day) is not int or not 0 <= day <= 6 for day in value):
            raise serializers.ValidationError("Use os números de 0 (segunda) a 6 (domingo).")
        return sorted(set(value))

    def validate_blocked_dates(self, value):
        if not isinstance(value, list) or len(value) > 366:
            raise serializers.ValidationError("Informe até 366 datas bloqueadas.")
        for item in value:
            if not isinstance(item, str) or parse_date(item) is None:
                raise serializers.ValidationError("Use datas no formato AAAA-MM-DD.")
        return sorted(set(value))

    def validate(self, attrs):
        attrs = super().validate(attrs)
        opens = attrs.get("opens_at", getattr(self.instance, "opens_at", None))
        closes = attrs.get("closes_at", getattr(self.instance, "closes_at", None))
        if opens and closes and closes <= opens:
            raise serializers.ValidationError({"closes_at": "O encerramento precisa ser depois da abertura."})
        return attrs


class PublicAppointmentInput(serializers.Serializer):
    request_key = serializers.UUIDField()
    service_id = serializers.UUIDField()
    start_at = serializers.DateTimeField()
    name = serializers.CharField(max_length=160, min_length=2, trim_whitespace=True)
    phone = serializers.RegexField(r"^[0-9+() .-]{10,24}$", max_length=24)
    address = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


def _schedule(token):
    schedule = get_object_or_404(
        AppointmentSettings.objects.select_related("company", "business_unit"),
        public_token=token, is_enabled=True,
    )
    if not company_billing_available(schedule.company):
        raise NotFound()
    return schedule


def _public_service(service):
    return {
        "id": str(service.pk),
        "name": service.name,
        "description": service.description,
        "duration_minutes": service.duration_minutes,
        "price": str(service.promotional_price or service.sale_price) if service.promotional_price or service.sale_price else None,
    }


class PublicAppointmentView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (PublicBookingThrottle,)

    def get(self, request, token):
        schedule = _schedule(token)
        services = CatalogItem.objects.filter(
            company=schedule.company, business_unit=schedule.business_unit,
            kind=CatalogItem.Kind.SERVICE, is_active=True,
        ).order_by("name", "pk")
        payload = {
            "company_name": schedule.company.name,
            "business_unit_name": schedule.business_unit.trade_name or schedule.business_unit.name,
            "timezone": schedule.timezone_name,
            "require_address": schedule.require_address,
            "services": [_public_service(item) for item in services],
        }
        service_id = request.query_params.get("service_id")
        requested_day = parse_date(request.query_params.get("date", ""))
        if service_id and requested_day:
            service = get_object_or_404(services, pk=service_id)
            slots = available_slots(schedule, service, requested_day)
            payload["slots"] = [
                {"start_at": item["start_at"].isoformat(), "end_at": item["end_at"].isoformat()}
                for item in slots
            ]
        return Response(payload)

    def post(self, request, token):
        schedule = _schedule(token)
        serializer = PublicAppointmentInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        try:
            appointment, created = create_appointment(
                schedule.pk,
                service_id=values["service_id"],
                start_at=values["start_at"],
                name=values["name"],
                phone=values["phone"],
                address=values["address"],
                request_key=values["request_key"],
            )
        except DjangoValidationError as exc:
            raise ValidationError(getattr(exc, "message_dict", {"detail": exc.messages})) from exc
        local_zone = settings_timezone(schedule)
        return Response({
            "id": str(appointment.pk),
            "service_name": appointment.service_name,
            "start_at": appointment.start_at.astimezone(local_zone).isoformat(),
            "end_at": appointment.end_at.astimezone(local_zone).isoformat(),
            "status": appointment.status,
            "customer_token": str(appointment.customer_token),
            "created": created,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class PublicAppointmentManageView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (PublicBookingThrottle,)

    def get(self, request, customer_token):
        appointment = get_object_or_404(
            Appointment.objects.select_related("business_unit", "contact"),
            customer_token=customer_token,
        )
        schedule = AppointmentSettings.objects.filter(business_unit=appointment.business_unit).first()
        local_zone = settings_timezone(schedule) if schedule else ZoneInfo("America/Sao_Paulo")
        return Response({
            "service_name": appointment.service_name,
            "business_unit_name": appointment.business_unit.trade_name or appointment.business_unit.name,
            "timezone": local_zone.key,
            "start_at": appointment.start_at.astimezone(local_zone).isoformat(),
            "status": appointment.status,
        })

    def post(self, request, customer_token):
        with transaction.atomic():
            appointment = get_object_or_404(
                Appointment.objects.select_for_update().select_related("contact"),
                customer_token=customer_token,
            )
            action = request.data.get("action")
            if action == "request_cancellation":
                if appointment.status == Appointment.Status.CANCELLED:
                    return Response({"status": appointment.status})
                if appointment.status == Appointment.Status.COMPLETED:
                    raise ValidationError({"detail": "Esse atendimento já foi concluído."})
                if appointment.status != Appointment.Status.CANCELLATION_REQUESTED:
                    appointment.status = Appointment.Status.CANCELLATION_REQUESTED
                    appointment.cancellation_requested_at = timezone.now()
                    appointment.save(update_fields=("status", "cancellation_requested_at", "updated_at"))
                return Response({"status": appointment.status, "detail": "Pedido de cancelamento enviado à empresa."})

            if action == "update_birthday":
                try:
                    birthday = serializers.DateField(allow_null=True, required=False).run_validation(
                        request.data.get("date_of_birth")
                    )
                except serializers.ValidationError as exc:
                    raise ValidationError({"date_of_birth": exc.detail}) from exc
                contact = appointment.contact
                contact.date_of_birth = birthday
                fields = ["date_of_birth", "updated_at"]
                if "birthday_marketing_consent" in request.data:
                    consent = request.data["birthday_marketing_consent"]
                    if not isinstance(consent, bool):
                        raise ValidationError({"birthday_marketing_consent": "Informe verdadeiro ou falso."})
                    now = timezone.now()
                    if consent:
                        contact.birthday_marketing_consent_at = now
                        contact.birthday_marketing_consent_source = "link de gerenciamento de agendamento"
                        contact.birthday_marketing_opted_out_at = None
                    else:
                        contact.birthday_marketing_consent_at = None
                        contact.birthday_marketing_consent_source = ""
                        contact.birthday_marketing_opted_out_at = now
                    fields.extend(("birthday_marketing_consent_at", "birthday_marketing_consent_source",
                                   "birthday_marketing_opted_out_at"))
                contact.save(update_fields=fields)
                return Response({"saved": True})
            raise ValidationError({"action": "Ação não reconhecida."})


class CompanyAppointmentSettingsView(APIView):
    permission_classes = (IsAuthenticated,)

    def _get(self, request, company_id, business_unit_id=None):
        company, _ = _company_for_request(request, company_id, "admin")
        units = BusinessUnit.objects.filter(company=company, is_active=True)
        if business_unit_id:
            unit = get_object_or_404(units, pk=business_unit_id)
        else:
            unit = get_object_or_404(units, is_default=True)
        settings_obj, _ = AppointmentSettings.objects.get_or_create(
            company=company, business_unit=unit,
        )
        return settings_obj

    def get(self, request, company_id):
        settings_obj = self._get(request, company_id, request.query_params.get("business_unit_id"))
        return Response(AppointmentSettingsSerializer(settings_obj).data)

    def patch(self, request, company_id):
        settings_obj = self._get(request, company_id, request.data.get("business_unit_id"))
        serializer = AppointmentSettingsSerializer(settings_obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class CompanyAppointmentListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        company, _ = _company_for_request(request, company_id)
        queryset = Appointment.objects.filter(company=company).select_related(
            "contact", "service", "business_unit",
        ).order_by("start_at", "pk")
        state = request.query_params.get("status")
        if state:
            queryset = queryset.filter(status=state)
        if request.query_params.get("business_unit_id"):
            queryset = queryset.filter(business_unit_id=request.query_params["business_unit_id"])
        rows = queryset[:200]
        return Response([{
            "id": str(item.pk), "contact_id": item.contact_id,
            "customer_name": item.contact.name, "customer_phone": item.contact.phone,
            "service_name": item.service_name, "business_unit_id": str(item.business_unit_id),
            "start_at": item.start_at, "end_at": item.end_at, "customer_address": item.customer_address,
            "status": item.status, "payment_status": item.payment_status,
            "cancellation_requested_at": item.cancellation_requested_at,
            "created_at": item.created_at,
        } for item in rows])


class CompanyAppointmentActionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, company_id, appointment_id, action):
        company, _ = _company_for_request(request, company_id)
        with transaction.atomic():
            appointment = get_object_or_404(
                Appointment.objects.select_for_update(), company=company, pk=appointment_id,
            )
            if action == "approve-cancellation":
                if appointment.status != Appointment.Status.CANCELLATION_REQUESTED:
                    raise ValidationError({"detail": "O cliente não solicitou cancelamento."})
                appointment.status = Appointment.Status.CANCELLED
                appointment.cancelled_at = timezone.now()
                appointment.save(update_fields=("status", "cancelled_at", "updated_at"))
            elif action == "complete":
                if appointment.status != Appointment.Status.CONFIRMED:
                    raise ValidationError({"detail": "Só é possível concluir um atendimento confirmado."})
                appointment.status = Appointment.Status.COMPLETED
                appointment.save(update_fields=("status", "updated_at"))
            elif action == "no-show":
                if appointment.status != Appointment.Status.CONFIRMED:
                    raise ValidationError({"detail": "Só é possível marcar ausência em um atendimento confirmado."})
                appointment.status = Appointment.Status.NO_SHOW
                appointment.save(update_fields=("status", "updated_at"))
            else:
                raise NotFound("Ação não encontrada.")
        return Response({"id": str(appointment.pk), "status": appointment.status})


class ContactActivityView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id, contact_id):
        company, _ = _company_for_request(request, company_id)
        contact = get_object_or_404(Contact, company=company, pk=contact_id)
        activities = []
        for appointment in Appointment.objects.filter(company=company, contact=contact).order_by("-created_at")[:100]:
            activities.append({
                "kind": "appointment", "id": str(appointment.pk),
                "item": appointment.service_name, "status": appointment.status,
                "payment_status": appointment.payment_status, "date": appointment.start_at,
            })
        for purchase in CatalogPurchase.objects.filter(
            connection__company=company, contact=contact,
        ).order_by("-created_at")[:100]:
            if purchase.state == "paid":
                continue
            activities.append({
                "kind": "checkout", "id": str(purchase.pk),
                "item": ", ".join(row.get("name", "Item") for row in purchase.items),
                "status": "not_finalized" if purchase.state in {"creating", "ready", "review"} else purchase.state,
                "payment_status": purchase.state, "amount": str(purchase.amount), "date": purchase.created_at,
            })
        for sale in Sale.objects.filter(company=company, contact=contact).prefetch_related("lines").order_by("-sold_at")[:100]:
            activities.append({
                "kind": "purchase", "id": str(sale.pk),
                "item": ", ".join(line.name for line in sale.lines.all()),
                "status": sale.status,
                "payment_status": "refunded" if sale.status == Sale.Status.CANCELLED else "confirmed",
                "amount": str(sale.total), "date": sale.sold_at,
            })
        for order in Order.objects.filter(company=company, conversation__contact=contact).order_by("-created_at")[:100]:
            if Sale.objects.filter(order=order).exists():
                continue
            activities.append({
                "kind": "order", "id": str(order.pk),
                "item": ", ".join(row.get("name", "Item") for row in order.items if isinstance(row, dict)),
                "status": order.status,
                "payment_status": (
                    order.merchant_checkout.state
                    if hasattr(order, "merchant_checkout") else "pending"
                ),
                "amount": str(order.total) if order.total is not None else None, "date": order.created_at,
            })
        activities.sort(key=lambda row: row["date"], reverse=True)
        return Response(activities[:200])
