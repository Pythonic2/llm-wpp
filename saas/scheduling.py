"""Availability and booking rules for public service appointments."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Appointment, AppointmentSettings, CatalogItem, Contact


ACTIVE_APPOINTMENT_STATUSES = (
    Appointment.Status.CONFIRMED,
    Appointment.Status.CANCELLATION_REQUESTED,
)


def settings_timezone(schedule):
    try:
        return ZoneInfo(schedule.timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValidationError({"timezone_name": "Fuso horário inválido."}) from exc


def service_duration(schedule, service):
    return service.duration_minutes or schedule.default_duration_minutes


def is_bookable_date(schedule, day, now=None):
    now = now or timezone.now()
    local_today = now.astimezone(settings_timezone(schedule)).date()
    if day < local_today or day > local_today + timedelta(days=schedule.booking_window_days):
        return False
    if day.weekday() in schedule.closed_weekdays or day.isoformat() in schedule.blocked_dates:
        return False
    return True


def available_slots(schedule, service, day, now=None):
    """Return local slot datetimes whose overlap remains below configured capacity."""
    now = now or timezone.now()
    if not schedule.is_enabled or service.company_id != schedule.company_id:
        return []
    if service.business_unit_id != schedule.business_unit_id or service.kind != CatalogItem.Kind.SERVICE or not service.is_active:
        return []
    if not is_bookable_date(schedule, day, now):
        return []

    local_zone = settings_timezone(schedule)
    opening = datetime.combine(day, schedule.opens_at).replace(tzinfo=local_zone)
    closing = datetime.combine(day, schedule.closes_at).replace(tzinfo=local_zone)
    duration = timedelta(minutes=service_duration(schedule, service))
    buffer = timedelta(minutes=schedule.buffer_minutes)
    interval = timedelta(minutes=schedule.slot_interval_minutes)
    first_start = now + timedelta(minutes=schedule.minimum_notice_minutes)
    slots = []
    candidate = opening
    while candidate + duration <= closing:
        end = candidate + duration
        if candidate >= first_start:
            overlaps = Appointment.objects.filter(
                company=schedule.company,
                business_unit=schedule.business_unit,
                status__in=ACTIVE_APPOINTMENT_STATUSES,
                start_at__lt=end + buffer,
                end_at__gt=candidate - buffer,
            ).count()
            if overlaps < schedule.max_simultaneous:
                slots.append({"start_at": candidate, "end_at": end})
        candidate += interval
    return slots


def upsert_booking_contact(company, *, name, phone, address=""):
    phone = "".join(character for character in str(phone) if character.isdigit())
    if not 10 <= len(phone) <= 15:
        raise ValidationError({"phone": "Informe telefone com DDD e código do país."})
    # Serialize new-contact creation per company too; locking only an existing
    # matching row leaves a race when two first-time checkouts arrive together.
    type(company).objects.select_for_update().get(pk=company.pk)
    contact = Contact.objects.select_for_update().filter(company=company).filter(
        Q(wa_id=phone) | Q(phone=phone)
    ).order_by("pk").first()
    if contact is None:
        return Contact.objects.create(
            company=company, name=name.strip(), phone=phone,
            service_address=address.strip(),
        )
    fields = []
    if name.strip() and not contact.name:
        contact.name = name.strip()
        fields.append("name")
    if phone and not contact.phone:
        contact.phone = phone
        fields.append("phone")
    if address.strip() and not contact.service_address:
        contact.service_address = address.strip()
        fields.append("service_address")
    if fields:
        contact.save(update_fields=(*fields, "updated_at"))
    return contact


@transaction.atomic
def create_appointment(schedule_id, *, service_id, start_at, name, phone, address, request_key):
    schedule = AppointmentSettings.objects.select_for_update().select_related(
        "company", "business_unit"
    ).get(pk=schedule_id, is_enabled=True)
    service = CatalogItem.objects.select_for_update().filter(
        pk=service_id, company=schedule.company, business_unit=schedule.business_unit,
        kind=CatalogItem.Kind.SERVICE, is_active=True,
    ).first()
    if service is None:
        raise ValidationError({"service_id": "Esse serviço não está disponível para agendamento."})
    if schedule.require_address and not address.strip():
        raise ValidationError({"address": "Informe o endereço para esse atendimento."})

    existing = Appointment.objects.filter(company=schedule.company, request_key=request_key).first()
    if existing:
        return existing, False

    local_zone = settings_timezone(schedule)
    if timezone.is_naive(start_at):
        start_at = start_at.replace(tzinfo=local_zone)
    start_at = start_at.astimezone(local_zone)
    day = start_at.date()
    requested = start_at.replace(second=0, microsecond=0)
    candidates = available_slots(schedule, service, day)
    selected = next((slot for slot in candidates if slot["start_at"] == requested), None)
    if selected is None:
        raise ValidationError({"start_at": "Esse horário acabou de ficar indisponível. Escolha outro."})

    contact = upsert_booking_contact(
        schedule.company, name=name, phone=phone, address=address,
    )
    appointment = Appointment.objects.create(
        company=schedule.company, business_unit=schedule.business_unit,
        contact=contact, service=service, service_name=service.name,
        start_at=selected["start_at"], end_at=selected["end_at"],
        customer_address=address.strip(), request_key=request_key,
    )
    return appointment, True
