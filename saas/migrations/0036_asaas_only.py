"""Remove the retired provider field after legacy rows have been deleted."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('saas', '0035_remove_billingcheckout_mercado_pago_subscription_id_and_more'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='billingcheckout',
            name='mercado_pago_subscription_id',
        ),
        migrations.AlterField(
            model_name='billingcheckout',
            name='provider',
            field=models.CharField(choices=[('asaas', 'Asaas')], default='asaas', max_length=16),
        ),
    ]
