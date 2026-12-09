"""ASGI entry point for the event stream service."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "gesttech.settings")

application = get_asgi_application()
