"""Self-service Gest Tech billing, separate from tenant commercial sales."""

import hashlib
import hmac
import json
import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .billing import (
    PAYMENT_GRACE, BillingProviderError, accessible_companies, active_environment, checkout_link,
    company_billing_available, number_capacity, unit_number_capacity, provision_checkout, cancel_subscription_at_period_end,
    entitled_environment_q,
)
from .billing_email import confirm_email, queue_verification_email
from .business_units import plan_for, unit_capacity
from .models import BillingCheckout, BillingCustomer, BillingEvent, BusinessUnit, Company, Membership, PlanVersion, WhatsAppNumber
from .asaas import AsaasClient, AsaasError, authentic_webhook, pix_instruction

User = get_user_model()


class PublicPricesView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()

    def get(self, request):
        version = 3
        plan = PlanVersion.objects.get(code="basic", version=version)
        response = Response({
            "first_company_price": str(plan.first_company_monthly_price),
            "extra_company_price": str(plan.extra_company_monthly_price),
            "extra_number_price": str(plan.additional_whatsapp_monthly_price),
            "included_numbers": plan.included_whatsapp_numbers,
            "provider_name": "Asaas",
            "test_mode": active_environment() == "sandbox",
            "checkout_enabled": not _public_test_blocked(),
        })
        response["Cache-Control"] = "no-store"
        return response


def _public_test_blocked():
    return active_environment() == "sandbox" and not settings.DEBUG


def _valid_tax_id(value):
    digits = re.sub(r"\D", "", value)
    if len(digits) not in {11, 14} or len(set(digits)) == 1:
        return False
    def digit(source, weights):
        result = (sum(int(number) * weight for number, weight in zip(source, weights)) * 10) % 11
        return 0 if result == 10 else result
    if len(digits) == 11:
        return (digit(digits[:9], range(10, 1, -1)) == int(digits[9])
                and digit(digits[:10], range(11, 1, -1)) == int(digits[10]))
    first = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    second = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    return digit(digits[:12], first) == int(digits[12]) and digit(digits[:13], second) == int(digits[13])


class PaymentInput(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=BillingCheckout.PaymentMethod.choices, default=BillingCheckout.PaymentMethod.CREDIT_CARD)
    tax_id = serializers.CharField(max_length=18, required=False, write_only=True)

    def validate(self, attrs):
        if attrs["payment_method"] == BillingCheckout.PaymentMethod.PIX:
            tax_id = re.sub(r"\D", "", attrs.get("tax_id", ""))
            if not _valid_tax_id(tax_id):
                raise serializers.ValidationError({"tax_id": "Informe CPF ou CNPJ válido para pagar por Pix."})
            attrs["tax_id"] = tax_id
        else:
            attrs.pop("tax_id", None)
        return attrs


class BillingProfileInput(serializers.Serializer):
    full_name = serializers.CharField(max_length=160)


class BillingSignupInput(PaymentInput, BillingProfileInput):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    company_name = serializers.CharField(max_length=160)
    def validate_email(self, value):
        return value.strip().lower()

    def validate_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return value


class PublicTrialInput(BillingProfileInput):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    company_name = serializers.CharField(max_length=160)

    def validate_email(self, value):
        return value.strip().lower()

    def validate_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        return value


class PublicTrialSignupView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "public_signup"

    @method_decorator(csrf_protect)
    def post(self, request):
        if not settings.GESTTECH_PUBLIC_URL or not settings.GESTTECH_FROM_EMAIL or (
                not settings.DEBUG and not all((settings.EMAIL_HOST, settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD))):
            return Response({"detail": "Cadastro temporariamente indisponível. Envio de e-mail não configurado."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        serializer = PublicTrialInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"]
        if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
            raise ValidationError({"email": "Este e-mail já está cadastrado. Entre na sua conta ou contate o suporte."})
        try:
            with transaction.atomic():
                user = User.objects.create_user(username=email, email=email, password=data["password"], is_active=False)
                user.first_name = data["full_name"].split()[0]
                user.save(update_fields=["first_name"])
                company = _new_company(data["company_name"])
                company.plan = PlanVersion.objects.get(code="basic", version=3)
                company.trial_expires_at = timezone.now() + timedelta(days=7)
                company.save(update_fields=["plan", "trial_expires_at"])
                Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
                profile = BillingCustomer.objects.create(user=user, full_name=data["full_name"])
                queue_verification_email(profile.pk)
        except IntegrityError as exc:
            raise ValidationError({"email": "Este e-mail já está cadastrado."}) from exc
        response = Response({"detail": "Confirme seu e-mail para começar a usar o teste gratuito."},
                            status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response


class BillingExtraCompanyInput(PaymentInput):
    company_name = serializers.CharField(max_length=160)
    billing_profile = BillingProfileInput(required=False)
    billing_email = serializers.EmailField(max_length=254, required=False)


class BillingExtraNumberInput(PaymentInput):
    billing_profile = BillingProfileInput(required=False)
    billing_email = serializers.EmailField(max_length=254, required=False)

    def validate(self, attrs):
        if set(self.initial_data) - set(self.fields):
            raise serializers.ValidationError({"detail": "Campo não permitido nesta compra."})
        return super().validate(attrs)


def _new_company(name):
    from django.utils.text import slugify
    label = name.strip()
    slug = (slugify(label)[:35].rstrip("-") or "empresa") + "-" + uuid.uuid4().hex[:12]
    return Company.objects.create(name=label, slug=slug, billing_status=Company.BillingStatus.PENDING)


def _response(checkout):
    link_available = (checkout.status == BillingCheckout.Status.PENDING
                      and checkout.provider == BillingCheckout.Provider.ASAAS
                      and checkout.payment_environment == active_environment())
    return {
        "id": str(checkout.pk), "status_token": str(checkout.status_token),
        "status": checkout.status, "kind": checkout.kind, "amount": str(checkout.amount),
        "payment_method": checkout.payment_method,
        "checkout_url": checkout_link(checkout) if link_available else "",
    }


def _provision_response(checkout, *, tax_id=None):
    try:
        checkout = provision_checkout(checkout, tax_id=tax_id)
    except BillingProviderError as exc:
        checkout.refresh_from_db()
        return Response({**_response(checkout), "detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response(_response(checkout), status=status.HTTP_201_CREATED)


def _existing_checkout_response(checkout, *, tax_id=None):
    if (checkout.status == BillingCheckout.Status.PENDING
            and not checkout.asaas_checkout_id
            and not checkout.asaas_subscription_id
            and not checkout.checkout_started_at):
        return _provision_response(checkout, tax_id=tax_id)
    return Response(_response(checkout), status=status.HTTP_200_OK)


class PublicSignupView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "public_signup"

    @method_decorator(csrf_protect)
    def post(self, request):
        payment_required = (settings.ASAAS_API_KEY, settings.ASAAS_WEBHOOK_AUTH_TOKEN)
        required = (*payment_required, settings.GESTTECH_PUBLIC_URL, settings.GESTTECH_FROM_EMAIL)
        smtp_required = (settings.EMAIL_HOST, settings.EMAIL_HOST_USER, settings.EMAIL_HOST_PASSWORD)
        if _public_test_blocked():
            return Response({"detail": "Cadastro de teste indisponível neste ambiente público."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        if not all(required) or (not settings.DEBUG and not all(smtp_required)):
            return Response({"detail": "Cadastro temporariamente indisponível. Integração de pagamento ou e-mail não configurada."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        try:
            AsaasClient()
        except (BillingProviderError, AsaasError):
            return Response({"detail": "Cadastro temporariamente indisponível. Integração de pagamento não configurada."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        serializer = BillingSignupInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        email = data["email"]
        profile_fields = {"full_name": data["full_name"]}
        if User.objects.filter(email__iexact=email).exists() or User.objects.filter(username__iexact=email).exists():
            existing_user = User.objects.filter(username__iexact=email, email__iexact=email).first()
            if existing_user and not existing_user.is_active and existing_user.check_password(data["password"]):
                existing_checkout = BillingCheckout.objects.filter(
                    user=existing_user, kind=BillingCheckout.Kind.FIRST_COMPANY,
                ).order_by("-created_at").first()
                if existing_checkout:
                    if existing_checkout.payment_environment != active_environment():
                        raise ValidationError({"detail": "Cadastro anterior pertence a outro ambiente. Contate o suporte."})
                    queue_verification_email(existing_user.billing_customer.pk)
                    return _existing_checkout_response(existing_checkout, tax_id=data.get("tax_id"))
                old_membership = Membership.objects.filter(
                    user=existing_user, role=Membership.Role.OWNER,
                    company__billing_status=Company.BillingStatus.PENDING,
                ).select_related("company").order_by("company__created_at").first()
                if old_membership and old_membership.company.name == data["company_name"]:
                    with transaction.atomic():
                        company = Company.objects.select_for_update().get(pk=old_membership.company_id)
                        if company.billing_checkouts.exists():
                            raise ValidationError({"detail": "Compra anterior em análise. Contate o suporte."})
                        company.plan = PlanVersion.objects.get(code="basic", version=3)
                        company.save(update_fields=["plan"])
                        profile = _profile_for_user(existing_user, profile_fields)
                        checkout = BillingCheckout.objects.create(
                            user=existing_user, company=company,
                            kind=BillingCheckout.Kind.FIRST_COMPANY,
                            amount=company.plan.first_company_monthly_price,
                            provider=BillingCheckout.Provider.ASAAS,
                            payment_method=data["payment_method"],
                            payment_environment=active_environment(),
                        )
                        queue_verification_email(profile.pk)
                    return _provision_response(checkout, tax_id=data.get("tax_id"))
            raise ValidationError({"email": "Este e-mail já está cadastrado. Entre na sua conta ou contate o suporte."})
        try:
            with transaction.atomic():
                user = User.objects.create_user(username=email, email=email, password=data["password"], is_active=False)
                user.first_name = data["full_name"].split()[0]
                user.save(update_fields=["first_name"])
                company = _new_company(data["company_name"])
                Membership.objects.create(user=user, company=company, role=Membership.Role.OWNER)
                profile = BillingCustomer.objects.create(user=user, **profile_fields)
                checkout = BillingCheckout.objects.create(
                    user=user, company=company, kind=BillingCheckout.Kind.FIRST_COMPANY,
                    amount=plan_for(company).first_company_monthly_price,
                    provider=BillingCheckout.Provider.ASAAS,
                    payment_method=data["payment_method"],
                    payment_environment=active_environment(),
                )
                queue_verification_email(profile.pk)
        except IntegrityError as exc:
            raise ValidationError({"email": "Este e-mail já está cadastrado."}) from exc
        return _provision_response(checkout, tax_id=data.get("tax_id"))


class PublicCheckoutStatusView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request, token):
        checkout = BillingCheckout.objects.filter(status_token=token).first()
        if checkout is None:
            return Response({"detail": "Compra não encontrada."}, status=status.HTTP_404_NOT_FOUND)
        response = Response({
            "status": checkout.status, "kind": checkout.kind, "amount": str(checkout.amount),
            "payment_method": checkout.payment_method,
            "checkout_url": checkout_link(checkout) if (checkout.status == BillingCheckout.Status.PENDING
                                                     and checkout.provider == BillingCheckout.Provider.ASAAS
                                                     and checkout.payment_environment == active_environment()) else "",
            "email_verified": bool(checkout.user.billing_customer.email_verified_at),
            "can_login": checkout.kind == BillingCheckout.Kind.FIRST_COMPANY and checkout.status == BillingCheckout.Status.PAID and checkout.user.is_active,
        })
        response["Cache-Control"] = "no-store"
        return response


class PublicCheckoutPixView(APIView):
    permission_classes = (AllowAny,)
    authentication_classes = ()
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "public_checkout_pix"

    def get(self, request, token):
        checkout = BillingCheckout.objects.filter(status_token=token).first()
        if checkout is None or checkout.payment_method != BillingCheckout.PaymentMethod.PIX:
            return Response({"detail": "Cobrança Pix não encontrada."}, status=status.HTTP_404_NOT_FOUND)
        if checkout.status != BillingCheckout.Status.PENDING:
            response = Response({"detail": "Esta cobrança não está pendente."}, status=status.HTTP_409_CONFLICT)
        else:
            cache_key = f"billing:pix-instruction:{checkout.pk}"
            instruction = cache.get(cache_key)
            if instruction is None:
                try:
                    instruction = pix_instruction(checkout)
                except AsaasError:
                    response = Response({"detail": "Não foi possível consultar o Pix agora. Tente novamente."},
                                        status=status.HTTP_503_SERVICE_UNAVAILABLE)
                else:
                    if instruction:
                        cache.set(cache_key, instruction, timeout=30)
                    response = Response(instruction or {"detail": "A cobrança Pix está sendo preparada."},
                                        status=status.HTTP_200_OK if instruction else status.HTTP_202_ACCEPTED)
            else:
                response = Response(instruction)
        response["Cache-Control"] = "no-store"
        return response


class PublicVerifyEmailView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "public_signup"

    @method_decorator(csrf_protect)
    def post(self, request):
        token = request.data.get("token")
        if not isinstance(token, str) or len(token) > 1000 or not confirm_email(token):
            raise ValidationError({"detail": "Link inválido ou expirado. Solicite um novo e-mail."})
        return Response({"verified": True})


class PublicResendEmailView(APIView):
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "public_signup"

    @method_decorator(csrf_protect)
    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()[:254]
        profile = BillingCustomer.objects.filter(user__email__iexact=email, email_verified_at__isnull=True).first()
        if profile:
            queue_verification_email(profile.pk)
        return Response({"detail": "Se houver um cadastro pendente, enviaremos um novo link."})


def _owner(request):
    membership = Membership.objects.filter(
        user=request.user, role=Membership.Role.OWNER,
        company__in=accessible_companies(),
    ).first()
    if not membership and not request.user.is_superuser:
        raise PermissionDenied("Somente o proprietário pode contratar recursos.")


def _set_billing_email(user, email):
    if user.email:
        return
    if not email:
        raise ValidationError({"billing_email": "Informe o e-mail de cobrança para continuar."})
    email = email.strip().lower()
    if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists() or User.objects.filter(username__iexact=email).exclude(pk=user.pk).exists():
        raise ValidationError({"billing_email": "Este e-mail já está vinculado a outra conta."})
    user.email = email
    user.save(update_fields=["email"])


def _profile_for_user(user, values):
    profile = BillingCustomer.objects.filter(user=user).first()
    if profile: return profile
    if not values: raise ValidationError({"billing_profile": "Informe seu nome para a primeira compra."})
    return BillingCustomer.objects.create(user=user, **values)


def _request_key(request):
    value = request.headers.get("Idempotency-Key", "").strip()
    if not value or len(value) > 128:
        raise ValidationError({"Idempotency-Key": "Informe uma chave única de até 128 caracteres."})
    return value


def _existing_request(user, request_key, request_hash):
    checkout = BillingCheckout.objects.filter(user=user, request_key=request_key).first()
    if checkout and (checkout.payment_environment != active_environment() or checkout.provider != BillingCheckout.Provider.ASAAS):
        raise ValidationError({"Idempotency-Key": "Use uma nova chave para este ambiente de pagamento."})
    if checkout and checkout.request_hash != request_hash:
        raise ValidationError({"Idempotency-Key": "Chave já usada com outros dados."})
    return checkout


def _recover_pending_checkout(user, *, kind, request_key, request_hash, payment_method, company_name=None, company_id=None, unit_name=None, business_unit_id=None):
    """Reuse a checkout whose provider creation was definitively rejected."""
    query = BillingCheckout.objects.select_for_update().filter(
        user=user, kind=kind, status=BillingCheckout.Status.PENDING,
        asaas_checkout_id__isnull=True,
        asaas_subscription_id__isnull=True, payment_method=payment_method,
        provider=BillingCheckout.Provider.ASAAS,
        checkout_started_at__isnull=True, payment_environment=active_environment(),
    )
    if company_name is not None:
        query = query.filter(company__name=company_name)
    if company_id is not None:
        query = query.filter(company_id=company_id)
    if unit_name is not None:
        query = query.filter(unit_name=unit_name)
    if business_unit_id is not None:
        query = query.filter(business_unit_id=business_unit_id)
    with transaction.atomic():
        checkout = query.order_by("-created_at").first()
        if checkout is None:
            return None
        checkout.request_key = request_key
        checkout.request_hash = request_hash
        checkout.save(update_fields=["request_key", "request_hash", "updated_at"])
        return checkout


class ExtraCompanyCheckoutView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "billing_purchase"

    def post(self, request):
        if _public_test_blocked():
            return Response({"detail": "Cobrança de teste indisponível neste ambiente público."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        _owner(request)
        serializer = BillingExtraCompanyInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        request_key = _request_key(request)
        request_hash = hashlib.sha256(json.dumps(request.data, sort_keys=True, default=str).encode()).hexdigest()
        existing = _existing_request(request.user, request_key, request_hash)
        if existing:
            return _existing_checkout_response(existing, tax_id=values.get("tax_id"))
        pending = _recover_pending_checkout(
            request.user, kind=BillingCheckout.Kind.EXTRA_COMPANY,
            request_key=request_key, request_hash=request_hash, payment_method=values["payment_method"], company_name=values["company_name"],
        )
        if pending:
            return _provision_response(pending, tax_id=values.get("tax_id"))
        try:
            with transaction.atomic():
                _set_billing_email(request.user, values.get("billing_email"))
                _profile_for_user(request.user, values.get("billing_profile"))
                company = _new_company(values["company_name"])
                Membership.objects.create(user=request.user, company=company, role=Membership.Role.OWNER)
                checkout = BillingCheckout.objects.create(
                    user=request.user, company=company, kind=BillingCheckout.Kind.EXTRA_COMPANY,
                    amount=plan_for(company).extra_company_monthly_price, request_key=request_key, request_hash=request_hash,
                    provider=BillingCheckout.Provider.ASAAS,
                    payment_method=values["payment_method"],
                    payment_environment=active_environment(),
                )
        except IntegrityError:
            existing = _existing_request(request.user, request_key, request_hash)
            if existing:
                return _existing_checkout_response(existing, tax_id=values.get("tax_id"))
            raise ValidationError({"detail": "Compra já em andamento. Consulte sua lista de empresas."})
        return _provision_response(checkout, tax_id=values.get("tax_id"))


class ExtraNumberCheckoutView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "billing_purchase"

    def post(self, request, company_id):
        if _public_test_blocked():
            return Response({"detail": "Cobrança de teste indisponível neste ambiente público."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        membership = Membership.objects.filter(
            user=request.user, company_id=company_id, role=Membership.Role.OWNER,
            company__archived_at__isnull=True,
        ).select_related("company").first()
        if membership is None and not request.user.is_superuser:
            raise PermissionDenied("Somente o proprietário desta empresa pode contratar números.")
        company = membership.company if membership else Company.objects.filter(pk=company_id, archived_at__isnull=True).first()
        if company is None:
            raise PermissionDenied("Empresa não encontrada.")
        if not company_billing_available(company):
            raise ValidationError({"detail": "A assinatura desta empresa não está ativa."})
        serializer = BillingExtraNumberInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        request_key = _request_key(request)
        request_hash = hashlib.sha256(json.dumps({
            "company_id": str(company_id), "data": request.data,
        }, sort_keys=True, default=str).encode()).hexdigest()

        def check_existing():
            checkout = _existing_request(request.user, request_key, request_hash)
            if checkout and (checkout.company_id != company_id or checkout.kind != BillingCheckout.Kind.EXTRA_NUMBER):
                raise ValidationError({"Idempotency-Key": "Chave já usada para outra compra."})
            return checkout

        existing = check_existing()
        if existing:
            return _existing_checkout_response(existing, tax_id=values.get("tax_id"))
        try:
            with transaction.atomic():
                company = Company.objects.select_for_update().get(pk=company_id)
                if not company_billing_available(company):
                    raise ValidationError({"detail": "A assinatura desta empresa não está ativa."})
                unit = BusinessUnit.objects.get(company=company, is_default=True)
                existing = check_existing()
                if existing:
                    checkout = existing
                else:
                    pending = _recover_pending_checkout(
                        request.user, kind=BillingCheckout.Kind.EXTRA_NUMBER,
                        request_key=request_key, request_hash=request_hash, payment_method=values["payment_method"],
                        company_id=company_id, business_unit_id=unit.pk,
                    )
                    if pending:
                        checkout = pending
                    else:
                        _set_billing_email(request.user, values.get("billing_email"))
                        _profile_for_user(request.user, values.get("billing_profile"))
                        plan = PlanVersion.objects.get(code="basic", version=3)
                        checkout = BillingCheckout.objects.create(
                            user=request.user, company=company, business_unit=unit,
                            kind=BillingCheckout.Kind.EXTRA_NUMBER,
                            amount=plan.additional_whatsapp_monthly_price,
                            request_key=request_key, request_hash=request_hash,
                            provider=BillingCheckout.Provider.ASAAS,
                            payment_method=values["payment_method"],
                            payment_environment=active_environment(),
                        )
        except IntegrityError:
            existing = check_existing()
            if existing:
                return _existing_checkout_response(existing, tax_id=values.get("tax_id"))
            raise ValidationError({"detail": "Compra já em andamento. Tente novamente."}) from None
        if existing:
            return _existing_checkout_response(checkout, tax_id=values.get("tax_id"))
        return _provision_response(checkout, tax_id=values.get("tax_id"))


class BillingProfileStatusView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        return Response({"configured": BillingCustomer.objects.filter(user=request.user).exists(),
                         "email_required": not bool(request.user.email),
                         "provider_name": "Asaas"})


class BillingQuotaView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, company_id):
        membership = Membership.objects.filter(user=request.user, company_id=company_id).select_related("company").first()
        if membership is None and not request.user.is_superuser:
            raise PermissionDenied("Empresa não encontrada.")
        company = membership.company if membership else Company.objects.get(pk=company_id)
        plan = plan_for(company)
        capacity = number_capacity(company)
        used = WhatsAppNumber.objects.filter(company=company, is_active=True).count()
        default_unit = company.business_units.get(is_default=True)
        default_used = WhatsAppNumber.objects.filter(company=company).filter(
            Q(business_unit=default_unit) | Q(business_unit__isnull=True),
        ).count()
        paid_extra_numbers = BillingCheckout.objects.filter(
            company=company, kind=BillingCheckout.Kind.EXTRA_NUMBER,
        ).filter(entitled_environment_q()).filter(
            Q(status=BillingCheckout.Status.PAID, overdue_since__isnull=True)
            | Q(status=BillingCheckout.Status.PAID, overdue_since__gte=timezone.now() - PAYMENT_GRACE)
            | Q(cancel_confirmed_at__isnull=False, cancel_access_until__gt=timezone.now()),
        ).count()
        return Response({
            "company_status": company.billing_status, "included_numbers": plan.included_whatsapp_numbers,
            "included_business_units": unit_capacity(company),
            "used_business_units": company.business_units.count(),
            "business_units_over_limit": company.business_units.count() > unit_capacity(company),
            "access_active": company_billing_available(company),
            "paid_extra_numbers": paid_extra_numbers,
            "number_capacity": capacity, "active_numbers": used,
            "registered_numbers": WhatsAppNumber.objects.filter(company=company).count(),
            "can_add_number": company_billing_available(company) and default_used < unit_number_capacity(default_unit),
            "unit_numbers": [{"unit_id": str(unit.pk), "unit_name": unit.name,
                              "capacity": unit_number_capacity(unit),
                              "used": unit.whatsapp_numbers.filter(is_active=True).count()}
                             for unit in company.business_units.all()],
            "numbers_over_limit": WhatsAppNumber.objects.filter(company=company).count() > capacity,
            "first_company_price": str(plan.first_company_monthly_price), "extra_company_price": str(plan.extra_company_monthly_price),
            "extra_number_price": str(PlanVersion.objects.get(code="basic", version=3).additional_whatsapp_monthly_price),
            "can_purchase": company_billing_available(company) and bool(
                request.user.is_superuser or membership and membership.role == Membership.Role.OWNER
            ),
        })


class SubscriptionListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        owned = Membership.objects.filter(user=request.user, role=Membership.Role.OWNER).values("company_id")
        visible = Q(company_id__in=owned)
        if request.user.is_superuser:
            visible |= Q(user=request.user)
        checkouts = BillingCheckout.objects.filter(
            visible,
            kind__in=[BillingCheckout.Kind.FIRST_COMPANY, BillingCheckout.Kind.EXTRA_COMPANY,
                     BillingCheckout.Kind.EXTRA_UNIT, BillingCheckout.Kind.EXTRA_NUMBER],
            status__in=[BillingCheckout.Status.PAID, BillingCheckout.Status.REVOKED],
        ).select_related("company").order_by("-created_at")
        return Response([{
            "id": str(item.pk), "company_id": str(item.company_id), "company_name": item.company.name,
            "kind": item.kind, "status": item.status, "amount": str(item.amount),
            "payment_method": item.payment_method,
            "payment_url": item.checkout_url if item.payment_method == BillingCheckout.PaymentMethod.PIX and item.status == BillingCheckout.Status.PAID else "",
            "cancel_requested_at": item.cancel_requested_at,
            "cancel_confirmed_at": item.cancel_confirmed_at,
            "access_until": item.cancel_access_until,
            "cancel_error": item.cancel_error,
            "can_cancel": (item.user_id == request.user.pk and item.status == BillingCheckout.Status.PAID and
                           not item.cancel_requested_at and bool(item.asaas_subscription_id)),
        } for item in checkouts])


class SubscriptionCancelView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "billing_purchase"

    def post(self, request, checkout_id):
        checkout = BillingCheckout.objects.select_related("company").filter(pk=checkout_id).first()
        if (checkout is None or checkout.user_id != request.user.pk or
                (not request.user.is_superuser and not Membership.objects.filter(
                    company=checkout.company, user=request.user, role=Membership.Role.OWNER,
                ).exists())):
            raise PermissionDenied("Assinatura não encontrada para este proprietário.")
        try:
            cancelled = cancel_subscription_at_period_end(checkout)
        except BillingProviderError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({
            "id": str(cancelled.pk), "status": cancelled.status,
            "access_until": cancelled.cancel_access_until,
            "cancel_confirmed_at": cancelled.cancel_confirmed_at,
        })


@csrf_exempt
def asaas_webhook(request):
    if request.method != "POST":
        return JsonResponse({"detail": "Método inválido."}, status=405)
    if not authentic_webhook(request.headers.get("asaas-access-token", "")):
        return JsonResponse({"detail": "Não autorizado."}, status=403)
    if len(request.body) > 128_000:
        return JsonResponse({"detail": "Evento muito grande."}, status=413)
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError("payload")
        event_id = str(payload.get("id") or "")
        event_type = str(payload.get("event") or "")
        # Asaas may append a numeric suffix after '&' to its event identifiers.
        if len(event_id) > 110 or not re.fullmatch(r"[A-Za-z0-9_-]+(?:&[0-9]+)?", event_id):
            raise ValueError("event")
        checkout_data = payload.get("checkout") if isinstance(payload.get("checkout"), dict) else {}
        payment_data = payload.get("payment") if isinstance(payload.get("payment"), dict) else {}
        checkout = None
        if event_type.startswith("CHECKOUT_"):
            checkout_id = str(checkout_data.get("id") or "")
            checkout = BillingCheckout.objects.filter(
                provider=BillingCheckout.Provider.ASAAS, asaas_checkout_id=checkout_id,
                payment_environment=active_environment(),
            ).first()
            if checkout is None or str(checkout.pk) != str(checkout_data.get("externalReference")):
                raise ValueError("checkout")
        elif event_type.startswith("PAYMENT_"):
            subscription_id = str(payment_data.get("subscription") or "")
            checkout = BillingCheckout.objects.filter(
                provider=BillingCheckout.Provider.ASAAS, asaas_subscription_id=subscription_id,
                payment_environment=active_environment(),
            ).first()
        if checkout is None:
            return JsonResponse({"ok": True})
        if event_type == "CHECKOUT_PAID" and checkout_data.get("status") != "PAID":
            raise ValueError("status")
        if event_type in {"CHECKOUT_PAID", "PAYMENT_CREATED", "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED", "PAYMENT_OVERDUE",
                          "PAYMENT_REFUNDED", "PAYMENT_CHARGEBACK_REQUESTED"}:
            from .tasks import reconcile_asaas_checkout
            with transaction.atomic():
                BillingEvent.objects.get_or_create(
                    event_id=f"asaas:{event_id}", defaults={"event_type": event_type, "checkout": checkout},
                )
            try:
                reconcile_asaas_checkout.delay(str(checkout.pk), event_type)
            except Exception:
                return JsonResponse({"detail": "Evento não enfileirado."}, status=503)
        elif event_type in {"CHECKOUT_CANCELED", "CHECKOUT_EXPIRED"}:
            with transaction.atomic():
                if not BillingEvent.objects.filter(event_id=f"asaas:{event_id}").exists():
                    BillingCheckout.objects.filter(pk=checkout.pk, status=BillingCheckout.Status.PENDING).update(
                        status=BillingCheckout.Status.CANCELLED if event_type == "CHECKOUT_CANCELED" else BillingCheckout.Status.EXPIRED,
                    )
                    BillingEvent.objects.create(event_id=f"asaas:{event_id}", event_type=event_type, checkout=checkout)
    except (ValueError, TypeError, AsaasError):
        return JsonResponse({"detail": "Evento não conciliado."}, status=400)
    return JsonResponse({"ok": True})
