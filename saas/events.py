"""Tenant-scoped invalidation events; customer content stays in the HTTP API."""

import json
import logging
import time
from functools import lru_cache

import redis
import redis.asyncio
from django.conf import settings
from django.db import transaction
from django.http import StreamingHttpResponse
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

logger = logging.getLogger(__name__)
EVENT_KINDS = {"order", "message", "conversation", "read", "sale"}
STREAM_SECONDS = 300


def _redis_url():
    return settings.DJANGO_CACHE_URL or settings.CELERY_BROKER_URL


def _company_channel(company_id):
    return f"gesttech:events:company:{company_id}"


def _user_channel(company_id, user_id):
    return f"gesttech:events:company:{company_id}:user:{user_id}"


@lru_cache(maxsize=1)
def _publisher():
    return redis.Redis.from_url(_redis_url(), socket_connect_timeout=1, socket_timeout=1)


def publish_change(*, company_id=None, user_id=None, kind, conversation_id=None, direction=None):
    """Publish after a committed write; broker failure must not fail the write."""
    if kind not in EVENT_KINDS or company_id is None or (kind == "read") != (user_id is not None):
        raise ValueError("Evento inválido.")
    payload = {"kind": kind}
    if kind == "message":
        payload["conversation_id"] = int(conversation_id)
        payload["direction"] = direction
    channel = _user_channel(company_id, user_id) if kind == "read" else _company_channel(company_id)
    try:
        _publisher().publish(channel, json.dumps(payload, separators=(",", ":")))
    except redis.RedisError:
        logger.warning("Evento de atualização não publicado; kind=%s", kind)


def queue_change(**event):
    transaction.on_commit(lambda: publish_change(**event))


def _public_event(data):
    if not isinstance(data, dict) or data.get("kind") not in EVENT_KINDS:
        return None
    kind = data["kind"]
    if kind != "message":
        return {"kind": kind}
    conversation_id, direction = data.get("conversation_id"), data.get("direction")
    if type(conversation_id) is not int or conversation_id <= 0 or direction not in {"in", "out"}:
        return None
    return {"kind": kind, "conversation_id": conversation_id, "direction": direction}


async def _stream(company_id, user_id):
    client = redis.asyncio.from_url(_redis_url(), socket_connect_timeout=2, socket_timeout=30)
    pubsub = client.pubsub()
    try:
        yield b"retry: 30000\n\n"
        await pubsub.subscribe(_company_channel(company_id), _user_channel(company_id, user_id))
        yield b"event: ready\ndata: {}\n\n"
        deadline = time.monotonic() + STREAM_SECONDS
        while (remaining := deadline - time.monotonic()) > 0:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=min(20, remaining))
            if message is None:
                yield b": heartbeat\n\n"
                continue
            try:
                data = json.loads(message["data"])
            except (TypeError, ValueError, KeyError):
                continue
            public = _public_event(data)
            if public:
                yield f"event: change\ndata: {json.dumps(public, separators=(',', ':'))}\n\n".encode()
    except redis.RedisError:
        logger.warning("Fluxo de atualizações interrompido por indisponibilidade do Redis.")
    finally:
        await pubsub.aclose()
        await client.aclose()


class CompanyEventStreamView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        from .api import _company_for_request

        company, _ = _company_for_request(request, company_id)
        response = StreamingHttpResponse(
            _stream(company.pk, request.user.pk), content_type="text/event-stream; charset=utf-8",
        )
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response
