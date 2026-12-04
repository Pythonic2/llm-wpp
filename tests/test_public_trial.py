"""Public trial creates temporary access without a payment provider."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core import signing
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from saas.billing import company_billing_available
from saas.billing_email import SALT, send_verification_email
from saas.models import BillingCheckout, Company, Membership


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def clear_trial_throttle():
    cache.clear()


@pytest.fixture
def trial_settings(settings):
    settings.DEBUG = True
    settings.GESTTECH_PUBLIC_URL = "https://crm.example.test"
    settings.GESTTECH_FROM_EMAIL = "noreply@example.test"
    return settings


def payload(**changes):
    return {
        "email": "teste@example.test", "password": "SenhaSegura123!",
        "company_name": "Empresa Teste", "full_name": "Pessoa Teste", **changes,
    }


def test_trial_requires_email_and_expires_without_checkout(client, trial_settings):
    before = timezone.now()
    response = client.post(reverse("api-public-trial"), payload())
    assert response.status_code == 201, response.json()
    user = get_user_model().objects.get(email="teste@example.test")
    company = Membership.objects.get(user=user).company
    assert not user.is_active
    assert company.billing_status == Company.BillingStatus.PENDING
    assert before + timedelta(days=7) <= company.trial_expires_at <= timezone.now() + timedelta(days=7)
    assert company_billing_available(company)
    assert not BillingCheckout.objects.filter(company=company).exists()
    assert client.post(reverse("api-login"), {"username": user.email, "password": payload()["password"]}).status_code == 400

    token = signing.dumps({"user_id": user.pk, "email": user.email}, salt=SALT)
    assert client.post(reverse("api-public-verify-email"), {"token": token}).status_code == 200
    user.refresh_from_db()
    assert user.is_active
    login = client.post(reverse("api-login"), {"username": user.email, "password": payload()["password"]})
    assert login.status_code == 200
    assert len(login.json()["companies"]) == 1

    Company.objects.filter(pk=company.pk).update(trial_expires_at=timezone.now() - timedelta(seconds=1))
    company.refresh_from_db()
    assert not company_billing_available(company)
    assert client.get(reverse("api-companies")).json() == []
    assert not BillingCheckout.objects.filter(company=company).exists()


def test_duplicate_and_invalid_trial_do_not_extend_access(client, trial_settings):
    assert client.post(reverse("api-public-trial"), payload()).status_code == 201
    company = Company.objects.get(name="Empresa Teste")
    expires = company.trial_expires_at
    assert client.post(reverse("api-public-trial"), payload()).status_code == 400
    company.refresh_from_db()
    assert company.trial_expires_at == expires
    assert Company.objects.count() == 1
    assert client.post(reverse("api-public-trial"), payload(email="novo@example.test", password="short")).status_code == 400
    assert Company.objects.count() == 1


def test_trial_email_explains_duration_and_no_charge(client, trial_settings, mailoutbox):
    assert client.post(reverse("api-public-trial"), payload()).status_code == 201
    user = get_user_model().objects.get(email="teste@example.test")
    send_verification_email(user.billing_customer.pk)
    assert len(mailoutbox) == 1
    assert "7 dias começou no cadastro" in mailoutbox[0].body
    assert "Não há cobrança automática" in mailoutbox[0].body


def test_public_trial_requires_csrf(trial_settings):
    strict_client = Client(enforce_csrf_checks=True)
    response = strict_client.post(reverse("api-public-trial"), payload())
    assert response.status_code == 403
    assert not get_user_model().objects.filter(email="teste@example.test").exists()
