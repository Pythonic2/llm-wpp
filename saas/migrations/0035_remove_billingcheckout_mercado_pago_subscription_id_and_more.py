"""Remove only unpaid legacy checkout attempts before changing their schema."""

from django.db import migrations


def remove_unpaid_legacy_checkouts(apps, schema_editor):
    """The operator verified all remaining Mercado Pago checkouts have no payment."""
    Checkout = apps.get_model('saas', 'BillingCheckout')
    legacy = Checkout.objects.using(schema_editor.connection.alias).filter(provider='mercado_pago')
    if (legacy.exclude(status='pending').exists()
            or legacy.exclude(last_payment_id='').exists()
            or legacy.filter(paid_at__isnull=False).exists()
            or legacy.filter(last_due_date__isnull=False).exists()
            or legacy.filter(asaas_checkout_id__isnull=False).exists()
            or legacy.filter(asaas_subscription_id__isnull=False).exists()):
        raise RuntimeError('Checkout legado contém pagamento ou estado inesperado; migração interrompida.')
    legacy.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('saas', '0034_billingcheckout_asaas_checkout_id_and_more'),
    ]

    operations = [
        migrations.RunPython(remove_unpaid_legacy_checkouts, migrations.RunPython.noop),
    ]
