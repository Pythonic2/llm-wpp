from datetime import datetime, time, timedelta
import uuid

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from saas.models import Appointment, AppointmentSettings, CatalogItem, Contact
from saas.scheduling import available_slots, create_appointment

pytestmark = pytest.mark.django_db


@pytest.fixture
def schedule(tenant_data):
    company = tenant_data["company"]
    unit = company.business_units.get(is_default=True)
    service = CatalogItem.objects.create(
        company=company,
        business_unit=unit,
        name="Manutenção de ar-condicionado",
        kind=CatalogItem.Kind.SERVICE,
        duration_minutes=60,
        is_active=True,
    )
    settings = AppointmentSettings.objects.create(
        company=company,
        business_unit=unit,
        is_enabled=True,
        timezone_name="America/Sao_Paulo",
        opens_at=time(9),
        closes_at=time(12),
        slot_interval_minutes=30,
        default_duration_minutes=60,
        max_simultaneous=1,
        closed_weekdays=[],
        minimum_notice_minutes=0,
    )
    return settings, service


def upcoming_day(schedule):
    settings, _ = schedule
    day = timezone.now().astimezone(timezone.get_current_timezone()).date() + timedelta(days=2)
    while day.weekday() in settings.closed_weekdays:
        day += timedelta(days=1)
    return day


def test_available_slots_respect_capacity_and_cancellation_request(schedule):
    settings, service = schedule
    day = upcoming_day(schedule)
    now = datetime.combine(day, time(8), tzinfo=timezone.get_current_timezone())
    first = available_slots(settings, service, day, now=now)
    assert any(slot["start_at"].hour == 9 and slot["start_at"].minute == 0 for slot in first)

    appointment, created = create_appointment(
        settings.pk,
        service_id=service.pk,
        start_at=first[0]["start_at"],
        name="Cliente de teste",
        phone="5511999990000",
        address="",
        request_key=uuid.uuid4(),
    )
    assert created is True
    appointment.status = Appointment.Status.CANCELLATION_REQUESTED
    appointment.save(update_fields=("status", "updated_at"))

    remaining = available_slots(settings, service, day, now=now)
    assert first[0]["start_at"] not in [slot["start_at"] for slot in remaining]
    with pytest.raises(ValidationError):
        create_appointment(
            settings.pk,
            service_id=service.pk,
            start_at=first[0]["start_at"],
            name="Outro cliente",
            phone="5511888880000",
            address="",
            request_key=uuid.uuid4(),
        )


def test_booking_links_existing_contact_by_phone_and_is_idempotent(schedule, tenant_data):
    settings, service = schedule
    company = tenant_data["company"]
    existing = Contact.objects.create(company=company, name="Cliente conhecido", phone="5511999990001")
    day = upcoming_day(schedule)
    start_at = timezone.make_aware(datetime.combine(day, time(10)), timezone=timezone.get_current_timezone())
    key = uuid.uuid4()

    first, created = create_appointment(
        settings.pk,
        service_id=service.pk,
        start_at=start_at,
        name="Novo nome informado",
        phone=existing.phone,
        address="Rua de Teste, 1",
        request_key=key,
    )
    second, second_created = create_appointment(
        settings.pk,
        service_id=service.pk,
        start_at=start_at,
        name="Novo nome informado",
        phone=existing.phone,
        address="Rua de Teste, 1",
        request_key=key,
    )

    assert created is True
    assert second_created is False
    assert first.pk == second.pk
    assert first.contact_id == existing.pk
    assert Contact.objects.filter(company=company).count() == 2
