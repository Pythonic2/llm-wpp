import uuid
from datetime import time
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from pgvector.django import VectorField


DEFAULT_AI_INSTRUCTIONS = """Atue como uma pessoa da equipe de atendimento da empresa e responda em português do Brasil.
Seja natural, cordial, direto e prestativo. Responda como quem conhece a empresa e adapte o nível de detalhe à dúvida do cliente.
Não diga nem insinue que você consultou documentos, um sistema, uma base de conhecimento ou um contexto fornecido."""


def default_closed_weekdays():
    return [5, 6]


class Company(models.Model):
    class BillingStatus(models.TextChoices):
        LEGACY = "legacy", "Conta existente"
        PENDING = "pending", "Aguardando pagamento"
        ACTIVE = "active", "Ativa"
        SUSPENDED = "suspended", "Suspensa"

    class BusinessProfile(models.TextChoices):
        PRODUCTS = "products", "Produtos"
        SERVICES = "services", "Serviços"
        BOTH = "both", "Produtos e serviços"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    business_profile = models.CharField(max_length=16, choices=BusinessProfile.choices, blank=True)
    billing_status = models.CharField(max_length=12, choices=BillingStatus.choices, default=BillingStatus.LEGACY)
    plan = models.ForeignKey("PlanVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="companies")
    trial_expires_at = models.DateTimeField(null=True, blank=True, verbose_name="teste até")
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name="arquivada em")
    estimated_tax_percent = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    desired_margin_percent = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    ai_instructions = models.TextField(default=DEFAULT_AI_INSTRUCTIONS, max_length=8000)
    hot_lead_notifications_enabled = models.BooleanField(default=False)
    order_notifications_enabled = models.BooleanField(default=False)
    warm_follow_up_enabled = models.BooleanField(default=False)
    hot_lead_notification_phone = models.CharField(
        max_length=32,
        blank=True,
        help_text="WhatsApp que recebe alertas de conversas quentes e pedidos, com DDI e DDD",
    )
    checkout_logo_asset = models.ForeignKey("MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
                                            related_name="checkout_brand_companies")
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, through="Membership", related_name="companies")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self): return self.name


class PlanVersion(models.Model):
    code = models.CharField(max_length=32)
    version = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=100)
    included_business_units = models.PositiveSmallIntegerField(default=2)
    included_whatsapp_numbers = models.PositiveSmallIntegerField(default=2)
    first_company_monthly_price = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("249.90"), validators=[MinValueValidator(Decimal("0.01"))])
    extra_company_monthly_price = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("199.90"), validators=[MinValueValidator(Decimal("0.01"))])
    additional_whatsapp_monthly_price = models.DecimalField(max_digits=8, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("code", "version"), name="unique_plan_version")]

    def __str__(self): return f"{self.name} v{self.version}"


class PlanPriceRevision(models.Model):
    plan = models.ForeignKey(PlanVersion, on_delete=models.PROTECT, related_name="price_revisions")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    reason = models.TextField(max_length=2000)
    previous_prices = models.JSONField(default=dict)
    new_prices = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self): return f"Revisão de preços {self.pk} — {self.plan}"


class BusinessUnit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="business_units")
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80)
    trade_name = models.CharField(max_length=160, blank=True)
    activity_description = models.TextField(max_length=1000, blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    legacy_number_allowance = models.PositiveIntegerField(default=0)
    ai_instructions = models.TextField(blank=True, max_length=8000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("company", "slug"), name="unique_company_unit_slug"),
            models.UniqueConstraint(fields=("company",), condition=models.Q(is_default=True), name="unique_company_default_unit"),
        ]

    def __str__(self): return f"{self.name} — {self.company}"


class BusinessUnitEvent(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    business_unit = models.ForeignKey(BusinessUnit, null=True, on_delete=models.SET_NULL)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=40)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class BusinessUnitReview(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Em análise"
        DISMISSED = "dismissed", "Descartado"
        CONFIRMED = "confirmed", "Confirmado"

    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.SET_NULL)
    reason = models.TextField(max_length=2000)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    decision_reason = models.TextField(blank=True, max_length=2000)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Membership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Proprietário"
        ADMIN = "admin", "Administrador"
        AGENT = "agent", "Atendente"
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.AGENT)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "user"], name="unique_company_user")]


class StaffPasswordState(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_password_state")
    must_change_password = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WhatsAppNumber(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="whatsapp_numbers")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="whatsapp_numbers")
    phone_number_id = models.CharField(max_length=64, unique=True, help_text="ID do número na Meta")
    display_phone_number = models.CharField(max_length=32)
    business_account_id = models.CharField(max_length=64, blank=True)
    business_account_name = models.CharField(max_length=160, blank=True)
    access_token_encrypted = models.TextField(blank=True, editable=False)
    connection_mode = models.CharField(max_length=24, default="manual")
    connected_at = models.DateTimeField(null=True, blank=True)
    connection_error = models.TextField(blank=True)
    connection_state = models.CharField(max_length=24, default="connected")
    last_synced_at = models.DateTimeField(null=True, blank=True)
    history_sync_requested_at = models.DateTimeField(null=True, blank=True)
    contacts_sync_request_id = models.CharField(max_length=128, blank=True)
    history_sync_request_id = models.CharField(max_length=128, blank=True)
    ai_enabled = models.BooleanField(default=True)
    pause_ai_on_app_echo = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("Unidade pertence a outra empresa.")

    def __str__(self): return f"{self.display_phone_number} — {self.company}"


class EmbeddedSignupAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    standard_migration_consent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WhatsAppBusinessAccount(models.Model):
    business_account_id = models.CharField(max_length=64, primary_key=True)
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    name = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CoexistenceWebhookBatch(models.Model):
    fingerprint = models.CharField(max_length=64, unique=True)
    number = models.ForeignKey(WhatsAppNumber, on_delete=models.CASCADE)
    payload = models.JSONField()
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Contact(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="contacts")
    wa_id = models.CharField(max_length=64, blank=True, default="")
    name = models.CharField(max_length=160, blank=True)
    phone = models.CharField(max_length=32, blank=True)
    service_address = models.TextField(blank=True, max_length=1000)
    date_of_birth = models.DateField(null=True, blank=True)
    birthday_marketing_consent_at = models.DateTimeField(null=True, blank=True)
    birthday_marketing_consent_source = models.CharField(max_length=160, blank=True)
    birthday_marketing_opted_out_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    follow_up_consent_at = models.DateTimeField(null=True, blank=True)
    follow_up_consent_source = models.CharField(max_length=160, blank=True)
    follow_up_opted_out_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "wa_id"], condition=~models.Q(wa_id=""), name="unique_company_contact")]

    def __str__(self): return self.name or self.wa_id


class AppointmentSettings(models.Model):
    """Public schedule and capacity for one business unit."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="appointment_settings")
    business_unit = models.OneToOneField(BusinessUnit, on_delete=models.CASCADE, related_name="appointment_settings")
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    is_enabled = models.BooleanField(default=False)
    timezone_name = models.CharField(max_length=64, default="America/Sao_Paulo")
    opens_at = models.TimeField(default=time(9, 0))
    closes_at = models.TimeField(default=time(18, 0))
    slot_interval_minutes = models.PositiveSmallIntegerField(default=30)
    default_duration_minutes = models.PositiveSmallIntegerField(default=60)
    buffer_minutes = models.PositiveSmallIntegerField(default=0)
    max_simultaneous = models.PositiveSmallIntegerField(default=1)
    closed_weekdays = models.JSONField(default=default_closed_weekdays, blank=True)
    blocked_dates = models.JSONField(default=list, blank=True)
    require_address = models.BooleanField(default=False)
    booking_window_days = models.PositiveSmallIntegerField(default=90)
    minimum_notice_minutes = models.PositiveIntegerField(default=120)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("A unidade pertence a outra empresa.")
        if self.opens_at and self.closes_at and self.closes_at <= self.opens_at:
            raise ValidationError({"closes_at": "O encerramento precisa ser depois da abertura."})
        if not 5 <= self.slot_interval_minutes <= 240:
            raise ValidationError({"slot_interval_minutes": "Use um intervalo entre 5 e 240 minutos."})
        if not 5 <= self.default_duration_minutes <= 1440:
            raise ValidationError({"default_duration_minutes": "Use uma duração entre 5 minutos e 24 horas."})
        if self.max_simultaneous not in {*range(1, 6), *range(10, 1001, 5)}:
            raise ValidationError({"max_simultaneous": "Escolha entre 1 e 5 ou aumente em grupos de 5."})
        if not isinstance(self.closed_weekdays, list) or any(type(day) is not int or not 0 <= day <= 6 for day in self.closed_weekdays):
            raise ValidationError({"closed_weekdays": "Informe os dias fechados como números de 0 (segunda) a 6 (domingo)."})
        if not isinstance(self.blocked_dates, list) or any(not isinstance(day, str) for day in self.blocked_dates):
            raise ValidationError({"blocked_dates": "Informe as datas bloqueadas no formato AAAA-MM-DD."})


class Appointment(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmado"
        CANCELLATION_REQUESTED = "cancellation_requested", "Cancelamento solicitado"
        CANCELLED = "cancelled", "Cancelado"
        COMPLETED = "completed", "Concluído"
        NO_SHOW = "no_show", "Não compareceu"

    class PaymentStatus(models.TextChoices):
        NOT_REQUIRED = "not_required", "Não exige pagamento online"
        PENDING = "pending", "Pagamento pendente"
        CONFIRMED = "confirmed", "Pagamento confirmado"
        REFUNDED = "refunded", "Reembolsado"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="appointments")
    business_unit = models.ForeignKey(BusinessUnit, on_delete=models.RESTRICT, related_name="appointments")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="appointments")
    service = models.ForeignKey("CatalogItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="appointments")
    service_name = models.CharField(max_length=200)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    customer_address = models.TextField(blank=True, max_length=1000)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CONFIRMED)
    payment_status = models.CharField(max_length=16, choices=PaymentStatus.choices, default=PaymentStatus.NOT_REQUIRED)
    request_key = models.UUIDField()
    customer_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    cancellation_requested_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    google_event_id = models.CharField(max_length=128, blank=True)
    calendar_sync_status = models.CharField(max_length=16, default="not_connected")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("company", "request_key"), name="unique_company_appointment_request")]
        indexes = [models.Index(fields=("company", "start_at", "status"), name="appointment_company_start_idx")]

    def clean(self):
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("A unidade pertence a outra empresa.")
        if self.contact_id and self.contact.company_id != self.company_id:
            raise ValidationError("O cliente pertence a outra empresa.")
        if self.service_id and self.service.company_id != self.company_id:
            raise ValidationError("O serviço pertence a outra empresa.")
        if self.end_at <= self.start_at:
            raise ValidationError({"end_at": "O fim precisa ser depois do início."})


class Conversation(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Aberta"
        QUALIFYING = "qualifying", "Em qualificação"
        QUALIFIED = "qualified", "Qualificada"
        CLOSED = "closed", "Encerrada"
    class LeadTemperature(models.TextChoices):
        UNKNOWN = "unknown", "Não analisada"
        HOT = "hot", "Quente"
        WARM = "warm", "Morna"
        COLD = "cold", "Fria"
    class OpportunityStatus(models.TextChoices):
        OPEN = "open", "Em aberto"
        WON = "won", "Ganha"
        LOST = "lost", "Perdida"
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="conversations")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="conversations")
    whatsapp_number = models.ForeignKey(WhatsAppNumber, on_delete=models.RESTRICT, related_name="conversations")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="conversations")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    lead_stage = models.CharField(max_length=80, blank=True)
    lead_data = models.JSONField(default=dict, blank=True)
    lead_temperature = models.CharField(
        max_length=12, choices=LeadTemperature.choices, default=LeadTemperature.UNKNOWN
    )
    purchase_intent_score = models.PositiveSmallIntegerField(default=0)
    analysis_summary = models.TextField(blank=True)
    buying_signals = models.JSONField(default=list, blank=True)
    objections = models.JSONField(default=list, blank=True)
    recommended_action = models.CharField(max_length=500, blank=True)
    analyzed_at = models.DateTimeField(null=True, blank=True)
    hot_lead_notified_at = models.DateTimeField(null=True, blank=True)
    hot_lead_notification_message_id = models.CharField(max_length=128, blank=True)
    hot_lead_notification_fingerprint = models.CharField(max_length=64, blank=True)
    opportunity_status = models.CharField(
        max_length=12, choices=OpportunityStatus.choices, default=OpportunityStatus.OPEN
    )
    next_follow_up_at = models.DateTimeField(null=True, blank=True)
    follow_up_completed_at = models.DateTimeField(null=True, blank=True)
    ai_paused = models.BooleanField(default=False, help_text="Pausa respostas automáticas para atendimento humano")
    ai_paused_at = models.DateTimeField(null=True, blank=True)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="assigned_conversations")
    last_message_at = models.DateTimeField(null=True, blank=True)
    first_eligible_inbound_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "whatsapp_number", "contact"], name="unique_number_contact_conversation")]

    def clean(self):
        if self.whatsapp_number_id and self.whatsapp_number.company_id != self.company_id: raise ValidationError("Número pertence a outra empresa.")
        if self.contact_id and self.contact.company_id != self.company_id: raise ValidationError("Contato pertence a outra empresa.")
        if self.business_unit_id and self.business_unit.company_id != self.company_id: raise ValidationError("Unidade pertence a outra empresa.")


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "awaiting_approval", "Aguardando aprovação"
        APPROVED = "approved", "Aprovado"
        REJECTED = "rejected", "Rejeitado"
        CANCELLED = "cancelled", "Cancelado"

    class CustomerNoticeStatus(models.TextChoices):
        NOT_SENT = "not_sent", "Não enviado"
        SENDING = "sending", "Enviando"
        SENT = "sent", "Enviado"
        FAILED = "failed", "Falhou"
        BLOCKED = "blocked", "Janela fechada"
        UNKNOWN = "unknown", "Resultado incerto"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="orders")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="orders")
    conversation = models.ForeignKey(Conversation, on_delete=models.RESTRICT, related_name="orders")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING)
    items = models.JSONField(default=list, blank=True)
    total = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    surcharge_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_provider = models.CharField(max_length=16, blank=True)
    payment_method = models.CharField(max_length=12, blank=True)
    installments = models.PositiveSmallIntegerField(default=1)
    payment_expires_at = models.DateTimeField(null=True, blank=True)
    commercial_notes = models.TextField(blank=True)
    requested_for = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    request_context = models.JSONField(default=dict, db_default={}, blank=True, editable=False)
    source_message = models.ForeignKey(
        "Message", null=True, blank=True, on_delete=models.SET_NULL, related_name="created_orders"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="approved_orders",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    customer_notice_status = models.CharField(
        max_length=12, choices=CustomerNoticeStatus.choices, default=CustomerNoticeStatus.NOT_SENT,
    )
    customer_notice_error = models.CharField(max_length=200, blank=True)
    customer_notice_sent_at = models.DateTimeField(null=True, blank=True)
    notification_message_id = models.CharField(max_length=128, blank=True)
    notification_fingerprint = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["conversation", "source_message"],
                condition=models.Q(source_message__isnull=False),
                name="unique_order_source_message",
            )
        ]

    def clean(self):
        if self.conversation_id and self.conversation.company_id != self.company_id:
            raise ValidationError("Conversa pertence a outra empresa.")
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("Unidade pertence a outra empresa.")


class MerchantPaymentConnection(models.Model):
    class Provider(models.TextChoices):
        ASAAS = "asaas", "Asaas"
        MERCADO_PAGO = "mercado_pago", "Mercado Pago"

    class State(models.TextChoices):
        CONNECTED = "connected", "Conectada"
        DISCONNECTED = "disconnected", "Desconectada"
        REVIEW = "review", "Requer atenção"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="merchant_payment_connections")
    provider = models.CharField(max_length=16, choices=Provider.choices)
    environment = models.CharField(max_length=12, default="sandbox")
    state = models.CharField(max_length=16, choices=State.choices, default=State.DISCONNECTED)
    credentials_encrypted = models.TextField(blank=True, editable=False)
    credentials_hint = models.CharField(max_length=16, blank=True)
    account_id = models.CharField(max_length=100, blank=True)
    account_name = models.CharField(max_length=160, blank=True)
    webhook_token_encrypted = models.TextField(blank=True, editable=False)
    webhook_id = models.CharField(max_length=100, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    is_default = models.BooleanField(default=False)
    send_payment_confirmation = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "provider"], name="unique_company_merchant_provider"),
            models.UniqueConstraint(fields=["company"], condition=models.Q(is_default=True), name="unique_company_default_merchant_provider"),
        ]


class MerchantCheckout(models.Model):
    class State(models.TextChoices):
        CREATING = "creating", "Criando cobrança"
        READY = "ready", "Pronta"
        PAID = "paid", "Paga"
        REFUNDED = "refunded", "Reembolsada"
        CANCELLED = "cancelled", "Cancelada"
        EXPIRED = "expired", "Expirada"
        REVIEW = "review", "Conciliação necessária"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.OneToOneField(Order, on_delete=models.RESTRICT, related_name="merchant_checkout")
    connection = models.ForeignKey(MerchantPaymentConnection, on_delete=models.RESTRICT)
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    state = models.CharField(max_length=12, choices=State.choices, default=State.CREATING)
    provider_reference = models.CharField(max_length=120, blank=True)
    provider_url = models.URLField(max_length=1000, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_id = models.CharField(max_length=120, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class MerchantWebhookEvent(models.Model):
    connection = models.ForeignKey(MerchantPaymentConnection, on_delete=models.CASCADE)
    event_id = models.CharField(max_length=160)
    checkout = models.ForeignKey(MerchantCheckout, on_delete=models.CASCADE, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["connection", "event_id"], name="unique_merchant_webhook_event")]


class OrderStatusEvent(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="status_events")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="order_status_events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="order_status_events",
    )
    previous_status = models.CharField(max_length=24, choices=Order.Status.choices)
    new_status = models.CharField(max_length=24, choices=Order.Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.order_id and self.order.company_id != self.company_id:
            raise ValidationError("Pedido pertence a outra empresa.")


def message_attachment_upload_path(instance, filename):
    suffix = filename.rsplit(".", 1)[-1].lower()[:10] if "." in filename else "bin"
    return f"companies/{instance.company_id}/message-attachments/{uuid.uuid4()}.{suffix}"


class Message(models.Model):
    class Direction(models.TextChoices):
        INBOUND = "in", "Recebida"
        OUTBOUND = "out", "Enviada"
    class Status(models.TextChoices):
        RECEIVED = "received", "Recebida"
        PENDING = "pending", "Pendente"
        SENT = "sent", "Enviada"
        DELIVERED = "delivered", "Entregue"
        READ = "read", "Lida"
        FAILED = "failed", "Falhou"
    class AIStatus(models.TextChoices):
        NOT_APPLICABLE = "na", "Não aplicável"
        QUEUED = "queued", "Na fila"
        PROCESSING = "processing", "Processando"
        COMPLETED = "completed", "Concluído"
        SKIPPED = "skipped", "Ignorado"
        FAILED = "failed", "Falhou"
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="messages")
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    external_id = models.CharField(max_length=128, unique=True)
    idempotency_key = models.CharField(max_length=128, unique=True, null=True, blank=True)
    direction = models.CharField(max_length=3, choices=Direction.choices)
    message_type = models.CharField(max_length=32, default="text")
    text = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RECEIVED)
    raw_payload = models.JSONField(default=dict, blank=True)
    ai_status = models.CharField(max_length=16, choices=AIStatus.choices, default=AIStatus.NOT_APPLICABLE)
    ai_error = models.TextField(blank=True)
    response_to = models.OneToOneField("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_response")
    media_asset = models.ForeignKey(
        "MediaAsset", null=True, blank=True, on_delete=models.SET_NULL, related_name="messages"
    )
    source_media_id = models.CharField(max_length=128, blank=True)
    attachment = models.FileField(upload_to=message_attachment_upload_path, blank=True)
    attachment_name = models.CharField(max_length=255, blank=True)
    attachment_mime_type = models.CharField(max_length=120, blank=True)
    attachment_size = models.PositiveBigIntegerField(default=0)
    attachment_error = models.TextField(blank=True)
    transcription = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    def clean(self):
        if self.conversation_id and self.conversation.company_id != self.company_id: raise ValidationError("Conversa pertence a outra empresa.")


class ConversationReadState(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="read_states")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversation_read_states")
    last_read_message_id = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("conversation", "user"), name="unique_conversation_user_read_state")]


class FollowUpAttempt(models.Model):
    class Status(models.TextChoices):
        SENDING = "sending", "Enviando"
        SENT = "sent", "Enviado"
        FAILED = "failed", "Falhou"
        SKIPPED = "skipped", "Ignorado"
        UNKNOWN = "unknown", "Estado incerto"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="follow_up_attempts")
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="follow_up_attempts")
    trigger_message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="triggered_follow_ups")
    outbound_message = models.OneToOneField(Message, null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SENDING)
    text = models.TextField(blank=True)
    reason = models.CharField(max_length=160, blank=True)
    external_id = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("conversation", "trigger_message"), name="unique_warm_follow_up_cycle")]
        indexes = [models.Index(fields=("company", "created_at"), name="followup_company_created_idx")]


def knowledge_upload_path(instance, filename):
    return f"companies/{instance.company_id}/knowledge/{uuid.uuid4()}-{filename}"


class KnowledgeBase(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="knowledge_bases")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="knowledge_bases")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_company_knowledge_base")]
    def clean(self):
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("Unidade pertence a outra empresa.")
    def __str__(self): return f"{self.name} — {self.company}"


class KnowledgeDocument(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        PROCESSING = "processing", "Processando"
        READY = "ready", "Pronto"
        FAILED = "failed", "Falhou"
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="knowledge_documents")
    knowledge_base = models.ForeignKey(KnowledgeBase, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=200)
    file = models.FileField(upload_to=knowledge_upload_path)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.knowledge_base_id and self.knowledge_base.company_id != self.company_id: raise ValidationError("Base pertence a outra empresa.")
        if self.file and self.file.name.rsplit(".", 1)[-1].lower() not in {"pdf", "txt", "csv"}: raise ValidationError("Use PDF, TXT ou CSV.")


class KnowledgeDocumentShare(models.Model):
    document = models.ForeignKey(KnowledgeDocument, on_delete=models.CASCADE, related_name="unit_shares")
    business_unit = models.ForeignKey(BusinessUnit, on_delete=models.CASCADE, related_name="shared_documents")
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("document", "business_unit"), name="unique_document_unit_share")]

    def clean(self):
        if self.document_id and self.business_unit_id and self.document.company_id != self.business_unit.company_id:
            raise ValidationError("Documento e unidade pertencem a empresas diferentes.")


class KnowledgeChunk(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="knowledge_chunks")
    knowledge_base = models.ForeignKey(KnowledgeBase, on_delete=models.CASCADE, related_name="chunks")
    document = models.ForeignKey(KnowledgeDocument, on_delete=models.CASCADE, related_name="chunks")
    position = models.PositiveIntegerField()
    content = models.TextField()
    embedding = VectorField(dimensions=768)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=["document", "position"], name="unique_document_chunk_position")]


def media_upload_path(instance, filename):
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"{instance.company_id}/suas_midias/{uuid.uuid4()}.{suffix}"


class MediaCategory(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="media_categories")
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="children"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "parent", "name"],
                name="unique_company_media_category",
                nulls_distinct=False,
            )
        ]

    def clean(self):
        if self.parent_id and self.parent.company_id != self.company_id:
            raise ValidationError("Categoria pai pertence a outra empresa.")
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError("Uma categoria não pode ser pai dela mesma.")

    def __str__(self):
        return f"{self.name} — {self.company}"


class MediaAsset(models.Model):
    class FileType(models.TextChoices):
        IMAGE = "image", "Imagem"
        VIDEO = "video", "Vídeo"
        DOCUMENT = "document", "Documento"

    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        READY = "ready", "Pronto"
        FAILED = "failed", "Falhou"

    class MetaMediaStatus(models.TextChoices):
        MISSING = "missing", "Não enviado"
        VALID = "valid", "Válido"
        EXPIRED = "expired", "Expirado"
        FAILED = "failed", "Falhou"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="media_assets")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="media_assets")
    name = models.CharField(max_length=200)
    description = models.TextField(max_length=4000)
    category = models.ForeignKey(
        MediaCategory, null=True, blank=True, on_delete=models.SET_NULL, related_name="assets"
    )
    tags = models.JSONField(default=list, blank=True)
    keywords = models.JSONField(default=list, blank=True)
    file = models.FileField(upload_to=media_upload_path)
    file_type = models.CharField(max_length=16, choices=FileType.choices)
    mime_type = models.CharField(max_length=120)
    size = models.PositiveBigIntegerField()
    product_service = models.CharField(max_length=200, blank=True)
    search_text = models.TextField(max_length=8000)
    embedding = VectorField(dimensions=768, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    allow_ai_send = models.BooleanField(default=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    meta_media_id = models.CharField(max_length=128, blank=True)
    meta_media_status = models.CharField(
        max_length=16, choices=MetaMediaStatus.choices, default=MetaMediaStatus.MISSING
    )
    meta_media_updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        if self.category_id and self.category.company_id != self.company_id:
            raise ValidationError("Categoria pertence a outra empresa.")
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("Unidade pertence a outra empresa.")

    def __str__(self):
        return f"{self.name} — {self.company}"


@receiver(post_save, sender=Company)
def create_default_media_categories(sender, instance, created, **kwargs):
    if created:
        MediaCategory.objects.bulk_create(
            [
                MediaCategory(company=instance, name=name)
                for name in (
                    "Produtos", "Serviços", "Tutoriais", "Mídias gerais",
                    "Documentos", "Perguntas frequentes",
                )
            ],
            ignore_conflicts=True,
        )


@receiver(post_save, sender=Company)
def create_default_business_unit(sender, instance, created, **kwargs):
    if not created:
        return
    plan, _ = PlanVersion.objects.get_or_create(
        code="basic", version=3,
        defaults={
            "name": "Básico", "included_business_units": 1,
            "included_whatsapp_numbers": 1,
            "first_company_monthly_price": Decimal("149.90"),
            "extra_company_monthly_price": Decimal("89.90"),
            "additional_whatsapp_monthly_price": Decimal("29.90"),
        },
    )
    if instance.plan_id is None:
        Company.objects.filter(pk=instance.pk).update(plan=plan)
        instance.plan = plan
    BusinessUnit.objects.get_or_create(
        company=instance, is_default=True,
        defaults={"name": "Geral", "slug": "geral"},
    )


class CatalogCategory(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="catalog_categories")
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name"], name="unique_company_catalog_category")]


class CatalogItem(models.Model):
    class Kind(models.TextChoices):
        PRODUCT = "product", "Produto"
        SERVICE = "service", "Serviço"

    class PriceMode(models.TextChoices):
        FIXED = "fixed", "Preço fixo"
        FROM = "from", "A partir de"
        QUOTE = "quote", "Sob orçamento"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="catalog_items")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="catalog_items")
    category = models.ForeignKey(CatalogCategory, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    description = models.TextField(blank=True, max_length=4000)
    price_mode = models.CharField(max_length=12, choices=PriceMode.choices, default=PriceMode.QUOTE)
    sale_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    promotional_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    unit = models.CharField(max_length=40, default="unidade")
    billing_unit = models.CharField(max_length=40, blank=True)
    sku = models.CharField(max_length=80, blank=True)
    availability = models.CharField(max_length=160, blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    variants = models.JSONField(default=list, blank=True)
    internal_notes = models.TextField(blank=True)
    media_assets = models.ManyToManyField(MediaAsset, blank=True, related_name="catalog_items")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "sku"], condition=~models.Q(sku=""), name="unique_company_catalog_sku")]
        indexes = [models.Index(fields=["company", "kind", "is_active"])]

    def clean(self):
        if self.business_unit_id and self.business_unit.company_id != self.company_id:
            raise ValidationError("Unidade pertence a outra empresa.")


class CatalogLink(models.Model):
    """Only an explicit share creates a public capability. Deleting it revokes the link."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    item = models.ForeignKey(CatalogItem, null=True, blank=True, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company"], condition=models.Q(item__isnull=True), name="one_full_catalog_link"),
            models.UniqueConstraint(fields=["company", "item"], name="one_item_catalog_link"),
        ]


class CatalogPurchase(models.Model):
    """Checkout without an inbox conversation. Independent from the lifetime of a share link."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    connection = models.ForeignKey(MerchantPaymentConnection, on_delete=models.RESTRICT)
    business_unit = models.ForeignKey(BusinessUnit, on_delete=models.RESTRICT)
    contact = models.ForeignKey(Contact, null=True, blank=True, on_delete=models.SET_NULL, related_name="catalog_purchases")
    request_key = models.CharField(max_length=64, unique=True, editable=False)
    payload_hash = models.CharField(max_length=64, editable=False)
    buyer_encrypted = models.TextField(editable=False, blank=True)
    items = models.JSONField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    payment_method = models.CharField(max_length=12)
    expires_at = models.DateTimeField()
    state = models.CharField(max_length=12, choices=MerchantCheckout.State.choices, default=MerchantCheckout.State.CREATING)
    provider_reference = models.CharField(max_length=120, blank=True)
    provider_url = models.URLField(max_length=1000, blank=True)
    payment_id = models.CharField(max_length=120, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class PaymentMethod(models.Model):
    class Kind(models.TextChoices):
        PIX = "pix", "Pix"
        CREDIT = "credit", "Cartão de crédito"
        DEBIT = "debit", "Cartão de débito"
        BOLETO = "boleto", "Boleto"
        TRANSFER = "transfer", "Transferência"
        CASH = "cash", "Dinheiro"
        OTHER = "other", "Outro"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="payment_methods")
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    condition_label = models.CharField(max_length=100, blank=True)
    percent_fee = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    fixed_fee = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["company", "name", "condition_label"], name="unique_company_payment_method")]


class Sale(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmada"
        CANCELLED = "cancelled", "Cancelada"

    class Attribution(models.TextChoices):
        AI = "ai_assisted", "Assistida pela IA"
        HUMAN = "human", "Somente humano"
        EXTERNAL = "external", "Externa"
        UNKNOWN = "unknown", "Origem não identificada"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="sales")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="sales")
    contact = models.ForeignKey(Contact, on_delete=models.RESTRICT, related_name="sales")
    conversation = models.ForeignKey(Conversation, on_delete=models.RESTRICT, null=True, blank=True, related_name="sales")
    order = models.ForeignKey(Order, on_delete=models.RESTRICT, null=True, blank=True, related_name="sales")
    responsible = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="responsible_sales")
    responsible_name = models.CharField(max_length=160, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="confirmed_sales")
    sold_at = models.DateTimeField()
    confirmed_at = models.DateTimeField(auto_now_add=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    estimated_tax_percent = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    estimated_tax_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    expenses_complete = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.CONFIRMED)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="cancelled_sales")
    cancellation_reason = models.TextField(blank=True)
    attribution = models.CharField(max_length=16, choices=Attribution.choices, default=Attribution.UNKNOWN)
    ai_evidence_message = models.ForeignKey(Message, on_delete=models.SET_NULL, null=True, blank=True, related_name="assisted_sales")
    attribution_version = models.PositiveSmallIntegerField(default=1)
    attribution_note = models.CharField(max_length=300, blank=True)
    external_source = models.CharField(max_length=80, blank=True)
    external_reference = models.CharField(max_length=120, blank=True)
    idempotency_key = models.CharField(max_length=128)
    payload_hash = models.CharField(max_length=64)
    replaces_sale = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "idempotency_key"], name="unique_company_sale_key"),
            models.UniqueConstraint(fields=["order"], condition=models.Q(status="confirmed", order__isnull=False), name="unique_active_sale_order"),
            models.UniqueConstraint(fields=["company", "external_source", "external_reference"], condition=~models.Q(external_reference=""), name="unique_company_sale_external_ref"),
        ]
        indexes = [models.Index(fields=["company", "status", "sold_at"]), models.Index(fields=["company", "attribution", "sold_at"])]


class SaleLine(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="lines")
    catalog_item = models.ForeignKey(CatalogItem, on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=12, choices=CatalogItem.Kind.choices)
    category_name = models.CharField(max_length=120, blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    unit = models.CharField(max_length=40)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2)
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)


class SaleExpense(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="expenses")
    name = models.CharField(max_length=160)
    amount = models.DecimalField(max_digits=12, decimal_places=2)


class SalePayment(models.Model):
    class Kind(models.TextChoices):
        RECEIPT = "receipt", "Recebimento"
        REFUND = "refund", "Reembolso"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="payments")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    occurred_at = models.DateTimeField()
    method = models.ForeignKey(PaymentMethod, on_delete=models.SET_NULL, null=True, blank=True)
    method_name = models.CharField(max_length=100, blank=True)
    fee_percent = models.DecimalField(max_digits=6, decimal_places=3, null=True, blank=True)
    fee_fixed = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    fee_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    related_receipt = models.ForeignKey("self", on_delete=models.RESTRICT, null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    idempotency_key = models.CharField(max_length=128)
    payload_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["sale", "idempotency_key"], name="unique_sale_payment_key")]
        indexes = [models.Index(fields=["sale", "kind", "occurred_at"])]


class SaleEvent(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    kind = models.CharField(max_length=32)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class BillingCustomer(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="billing_customer")
    email_verified_at = models.DateTimeField(null=True, blank=True)
    full_name = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class BillingCheckout(models.Model):
    class Provider(models.TextChoices):
        ASAAS = "asaas", "Asaas"

    class PaymentMethod(models.TextChoices):
        CREDIT_CARD = "credit_card", "Cartão de crédito"
        PIX = "pix", "Pix mensal"

    class Kind(models.TextChoices):
        FIRST_COMPANY = "first_company", "Primeira empresa"
        EXTRA_COMPANY = "extra_company", "Empresa adicional"
        EXTRA_UNIT = "extra_unit", "Unidade adicional"
        EXTRA_NUMBER = "extra_number", "Número adicional"

    class Status(models.TextChoices):
        PENDING = "pending", "Aguardando pagamento"
        REVIEW = "review", "Conciliação necessária"
        PAID = "paid", "Pago"
        CANCELLED = "cancelled", "Cancelado"
        EXPIRED = "expired", "Expirado"
        REVOKED = "revoked", "Revogado"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="billing_checkouts")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="billing_checkouts")
    business_unit = models.ForeignKey(BusinessUnit, null=True, blank=True, on_delete=models.RESTRICT, related_name="billing_checkouts")
    unit_name = models.CharField(max_length=160, blank=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    provider = models.CharField(max_length=16, choices=Provider.choices, default=Provider.ASAAS)
    payment_method = models.CharField(max_length=12, choices=PaymentMethod.choices, default=PaymentMethod.CREDIT_CARD)
    payment_environment = models.CharField(max_length=10, default="sandbox")
    request_key = models.CharField(max_length=128, blank=True)
    request_hash = models.CharField(max_length=64, blank=True)
    status_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    asaas_checkout_id = models.CharField(max_length=80, null=True, blank=True, unique=True)
    asaas_customer_id = models.CharField(max_length=80, blank=True)
    asaas_subscription_id = models.CharField(max_length=80, null=True, blank=True, unique=True)
    last_payment_id = models.CharField(max_length=80, blank=True)
    last_due_date = models.DateField(null=True, blank=True)
    overdue_since = models.DateTimeField(null=True, blank=True)
    checkout_url = models.URLField(max_length=500, blank=True)
    checkout_started_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    cancel_requested_at = models.DateTimeField(null=True, blank=True)
    cancel_confirmed_at = models.DateTimeField(null=True, blank=True)
    cancel_access_until = models.DateTimeField(null=True, blank=True)
    cancel_error = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "request_key"], condition=~models.Q(request_key=""), name="unique_user_billing_request")]
        indexes = [models.Index(fields=["company", "kind", "status"])]


class BillingEvent(models.Model):
    event_id = models.CharField(max_length=120, unique=True)
    event_type = models.CharField(max_length=80)
    checkout = models.ForeignKey(BillingCheckout, on_delete=models.CASCADE, null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)


class AIUsageEvent(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="ai_usage_events")
    model_name = models.CharField(max_length=120)
    purpose = models.CharField(max_length=64)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    thinking_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    estimated_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=0)
    elapsed_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["company", "created_at"], name="ai_usage_company_date")]


