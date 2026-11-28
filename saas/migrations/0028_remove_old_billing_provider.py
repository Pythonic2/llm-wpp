from django.db import migrations


def discard_old_checkout_attempts(apps, schema_editor):
    Checkout = apps.get_model("saas", "BillingCheckout")
    Event = apps.get_model("saas", "BillingEvent")
    Company = apps.get_model("saas", "Company")
    Plan = apps.get_model("saas", "PlanVersion")
    old = Checkout.objects.using(schema_editor.connection.alias).filter(provider="asaas")
    if old.filter(status="paid").exists() or old.exclude(asaas_subscription_id__isnull=True).exclude(asaas_subscription_id="").exists():
        raise RuntimeError("Há cobrança antiga paga ou assinatura vinculada; revise antes da migração.")
    ids = list(old.values_list("pk", flat=True))
    Event.objects.using(schema_editor.connection.alias).filter(checkout_id__in=ids).delete()
    Event.objects.using(schema_editor.connection.alias).filter(checkout__isnull=True).delete()
    old.delete()
    current_plan = Plan.objects.using(schema_editor.connection.alias).get(code="basic", version=3)
    Company.objects.using(schema_editor.connection.alias).filter(plan__code="basic", plan__version=2).update(plan=current_plan)


class Migration(migrations.Migration):
    dependencies = [("saas", "0027_mercado_pago_checkout")]
    operations = [
        migrations.RunPython(discard_old_checkout_attempts, migrations.RunPython.noop),
    ]
