import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "unsafe-development-key")
DEBUG = env_bool("DJANGO_DEBUG")
ALLOWED_HOSTS = [x.strip() for x in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if x.strip()]
FRONTEND_ORIGINS = [x.strip() for x in os.getenv("FRONTEND_ORIGINS", "").split(",") if x.strip()]
CORS_ALLOWED_ORIGINS = FRONTEND_ORIGINS
CSRF_TRUSTED_ORIGINS = [
    x.strip()
    for x in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if x.strip()
]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", not DEBUG)
SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT")
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD")

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "rest_framework", "pgvector.django", "saas",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "whitenoise.middleware.WhiteNoiseMiddleware",
    "saas.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware", "saas.middleware.InitialPasswordMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "gesttech.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [], "APP_DIRS": True,
              "OPTIONS": {"context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth", "django.contrib.messages.context_processors.messages"]}}]
WSGI_APPLICATION = "gesttech.wsgi.application"
DB_SCHEMA = os.environ["DB_SCHEMA"].strip()
if not DB_SCHEMA.replace("_", "").isalnum() or DB_SCHEMA[0].isdigit():
    raise ValueError("DB_SCHEMA deve ser um identificador PostgreSQL válido.")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DB_NAME"],
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ["DB_HOST"],
        "PORT": os.getenv("DB_PORT", "5432"),
        "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "sslmode": os.getenv("DB_SSLMODE", "require"),
            "channel_binding": os.getenv("DB_CHANNEL_BINDING", "require"),
            "connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "10")),
            "options": f"-c search_path={DB_SCHEMA}",
        },
    }
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
GCS_BUCKET_NAME = os.getenv("GCS_BUCKET_NAME", "").strip()
if GCS_BUCKET_NAME:
    STORAGES["default"] = {
        "BACKEND": "storages.backends.gcloud.GoogleCloudStorage",
        "OPTIONS": {
            "bucket_name": GCS_BUCKET_NAME,
            "location": os.getenv("GCS_LOCATION", "crm/usuarios").strip("/"),
            "default_acl": None,
            "querystring_auth": True,
            "expiration": int(os.getenv("GCS_SIGNED_URL_EXPIRATION", "300")),
            "file_overwrite": False,
        },
    }
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
}
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TASK_ALWAYS_EAGER = os.getenv("CELERY_TASK_ALWAYS_EAGER", "false").lower() == "true"
DJANGO_CACHE_URL = os.getenv("DJANGO_CACHE_URL", "").strip()
if DJANGO_CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": DJANGO_CACHE_URL,
            "KEY_PREFIX": "gesttech",
        },
    }
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_CHAT_MODEL = os.environ["GEMINI_CHAT_MODEL"]
GEMINI_EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
GEMINI_EMBEDDING_DIMENSIONS = int(os.getenv("GEMINI_EMBEDDING_DIMENSIONS", "768"))
GEMINI_MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "200"))
GEMINI_ANALYSIS_MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_ANALYSIS_MAX_OUTPUT_TOKENS", "800"))
GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "minimal").strip().lower()
GEMINI_HISTORY_MAX_MESSAGES = int(os.getenv("GEMINI_HISTORY_MAX_MESSAGES", "8"))
GEMINI_RAG_TOP_K = int(os.getenv("GEMINI_RAG_TOP_K", "3"))
GEMINI_RAG_MAX_DISTANCE = float(os.getenv("GEMINI_RAG_MAX_DISTANCE", "0.45"))
GEMINI_RAG_CHUNK_MAX_CHARS = int(os.getenv("GEMINI_RAG_CHUNK_MAX_CHARS", "1200"))
GEMINI_INPUT_COST_PER_MILLION = float(os.getenv("GEMINI_INPUT_COST_PER_MILLION", "0"))
GEMINI_OUTPUT_COST_PER_MILLION = float(os.getenv("GEMINI_OUTPUT_COST_PER_MILLION", "0"))
GEMINI_THINKING_COST_PER_MILLION = float(os.getenv("GEMINI_THINKING_COST_PER_MILLION", "0"))
GEMINI_AUDIO_MODEL = os.getenv("GEMINI_AUDIO_MODEL", "").strip() or GEMINI_CHAT_MODEL
GEMINI_AUDIO_MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_AUDIO_MAX_OUTPUT_TOKENS", "1000"))
WHATSAPP_AUDIO_MAX_BYTES = int(os.getenv("WHATSAPP_AUDIO_MAX_BYTES", str(20 * 1024 * 1024)))
WHATSAPP_ATTACHMENT_MAX_BYTES = int(os.getenv("WHATSAPP_ATTACHMENT_MAX_BYTES", str(25 * 1024 * 1024)))
MEDIA_LIBRARY_MAX_BYTES = int(os.getenv("MEDIA_LIBRARY_MAX_BYTES", str(16 * 1024 * 1024)))
MEDIA_SEARCH_TOP_K = int(os.getenv("MEDIA_SEARCH_TOP_K", "5"))
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v26.0")
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
META_APP_ID = os.getenv("META_APP_ID", "")
META_EMBEDDED_SIGNUP_CONFIG_ID = os.getenv("META_EMBEDDED_SIGNUP_CONFIG_ID", "")
WHATSAPP_TOKEN_ENCRYPTION_KEY = os.getenv("WHATSAPP_TOKEN_ENCRYPTION_KEY", "")
MERCHANT_CREDENTIAL_ENCRYPTION_KEY = os.getenv("MERCHANT_CREDENTIAL_ENCRYPTION_KEY", "")
MERCADO_PAGO_APP_ID = os.getenv("MERCADO_PAGO_APP_ID", "")
MERCADO_PAGO_APP_SECRET = os.getenv("MERCADO_PAGO_APP_SECRET", "")
MERCADO_PAGO_WEBHOOK_SECRET = os.getenv("MERCADO_PAGO_WEBHOOK_SECRET", "")
MERCHANT_CONNECTIONS_ALLOW_PRODUCTION = env_bool("MERCHANT_CONNECTIONS_ALLOW_PRODUCTION")
MERCHANT_PAYMENTS_ALLOW_PRODUCTION = env_bool("MERCHANT_PAYMENTS_ALLOW_PRODUCTION")
MERCHANT_ASAAS_ENABLED = env_bool("MERCHANT_ASAAS_ENABLED")
ASAAS_API_KEY = os.getenv("ASAAS_API_KEY", "")
ASAAS_WEBHOOK_AUTH_TOKEN = os.getenv("ASAAS_WEBHOOK_AUTH_TOKEN", "")
ASAAS_BASE_URL = os.getenv("ASAAS_BASE_URL", "https://api-sandbox.asaas.com/v3").rstrip("/")
ASAAS_ALLOW_PRODUCTION = env_bool("ASAAS_ALLOW_PRODUCTION")
GESTTECH_PUBLIC_URL = os.getenv("GESTTECH_PUBLIC_URL", "http://localhost:5173" if DEBUG else "")
GESTTECH_FROM_EMAIL = os.getenv("GESTTECH_FROM_EMAIL", "")
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS")
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {"public_signup": "5/hour", "public_checkout_pix": "60/minute", "billing_purchase": "10/hour", "team_invite": "30/hour", "team_invite_accept": "30/hour", "team_staff_create": "20/hour", "catalog_import": "5/hour", "catalog_import_status": "120/minute", "login": "30/hour"}
CELERY_BEAT_SCHEDULE = {
    "scan-hot-lead-notifications": {
        "task": "saas.tasks.scan_hot_lead_notifications",
        "schedule": 5 * 60,
    },
    "scan-warm-follow-ups": {
        "task": "saas.tasks.scan_warm_follow_ups",
        "schedule": 10 * 60,
    },
    "reconcile-asaas-billing-daily": {
        "task": "saas.tasks.reconcile_asaas_billing",
        "schedule": 24 * 60 * 60,
    },
}
