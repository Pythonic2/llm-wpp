from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from saas.billing_api import asaas_webhook, mercado_pago_webhook

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("saas.urls")),
    path("pag", mercado_pago_webhook, name="mercado-pago-webhook"),
    path("pag/", mercado_pago_webhook),
    path("api/webhooks/asaas/", asaas_webhook, name="asaas-webhook"),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
