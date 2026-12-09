import asyncio
import json
from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from saas.events import _company_channel, _public_event, _stream, _user_channel, publish_change
from saas.models import Order


pytestmark = pytest.mark.django_db


def test_event_stream_requires_company_membership(tenant_data):
    company = tenant_data["company"]
    url = reverse("api-company-events", args=[company.pk])
    assert APIClient().get(url).status_code in {401, 403}
    client = APIClient()
    client.force_authenticate(user=tenant_data["other"])
    assert client.get(url).status_code == 404
    client.force_authenticate(user=tenant_data["user"])
    response = client.get(url)
    assert response.status_code == 200
    assert response.is_async
    assert response["Content-Type"].startswith("text/event-stream")
    assert response["X-Accel-Buffering"] == "no"


def test_order_event_is_published_only_after_commit(tenant_data, django_capture_on_commit_callbacks):
    company = tenant_data["company"]
    with patch("saas.events.publish_change") as publish:
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            Order.objects.create(company=company, conversation=tenant_data["conversation"])
        assert len(callbacks) == 1
        publish.assert_not_called()
        callbacks[0]()
        publish.assert_called_once_with(company_id=company.pk, kind="order")


def test_published_payload_has_no_customer_content(tenant_data):
    company = tenant_data["company"]
    with patch("saas.events._publisher") as publisher:
        publish_change(company_id=company.pk, kind="message", conversation_id=12, direction="in")
    channel, body = publisher.return_value.publish.call_args.args
    assert channel == _company_channel(company.pk)
    assert json.loads(body) == {"kind": "message", "conversation_id": 12, "direction": "in"}
    assert _public_event({"kind": "order", "phone": "5511999999999"}) == {"kind": "order"}
    assert _public_event({"kind": "message", "conversation_id": 12, "direction": "in", "text": "private"}) == {
        "kind": "message", "conversation_id": 12, "direction": "in",
    }
    assert _public_event({"kind": "message", "conversation_id": "12", "direction": "in"}) is None


def test_stream_subscribes_only_to_company_and_user_and_sends_change(tenant_data):
    company_id = tenant_data["company"].pk
    user_id = tenant_data["user"].pk

    class PubSub:
        async def subscribe(self, *channels):
            self.channels = channels

        async def get_message(self, **kwargs):
            return {"data": json.dumps({"kind": "order", "phone": "private"}).encode()}

        async def aclose(self):
            self.closed = True

    class Client:
        def __init__(self):
            self.subscription = PubSub()

        def pubsub(self):
            return self.subscription

        async def aclose(self):
            self.closed = True

    client = Client()
    async def consume():
        with patch("saas.events.redis.asyncio.from_url", return_value=client):
            stream = _stream(company_id, user_id)
            assert await anext(stream) == b"retry: 30000\n\n"
            assert await anext(stream) == b"event: ready\ndata: {}\n\n"
            assert await anext(stream) == b'event: change\ndata: {"kind":"order"}\n\n'
            assert client.subscription.channels == (_company_channel(company_id), _user_channel(company_id, user_id))
            await stream.aclose()

    asyncio.run(consume())
    assert client.subscription.closed and client.closed
