import pytest
from django.urls import reverse

from saas.models import Company


@pytest.mark.django_db
def test_admin_can_configure_whatsapp_alerts_with_required_number(client, tenant_data):
    company = tenant_data["company"]
    client.force_login(tenant_data["user"])
    url = reverse("api-company", args=[company.pk])
    missing = client.patch(url, {"order_notifications_enabled": True}, content_type="application/json")
    assert missing.status_code == 400
    response = client.patch(url, {
        "order_notifications_enabled": True,
        "hot_lead_notifications_enabled": True,
        "hot_lead_notification_phone": "+55 11 99999-9999",
    }, content_type="application/json")
    assert response.status_code == 200, response.json()
    company.refresh_from_db()
    assert company.order_notifications_enabled
    assert company.hot_lead_notifications_enabled
    assert company.hot_lead_notification_phone

    client.force_login(tenant_data["other"])
    forbidden = client.patch(url, {"order_notifications_enabled": False}, content_type="application/json")
    assert forbidden.status_code in (403, 404)
    company.refresh_from_db()
    assert company.order_notifications_enabled
