from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0026_basic_plan_v3")]
    operations = [
        migrations.AddField(
            model_name="billingcheckout", name="provider",
            field=models.CharField(max_length=16, choices=[("asaas", "Asaas"), ("mercado_pago", "Mercado Pago")], default="asaas"),
        ),
        migrations.AddField(
            model_name="billingcheckout", name="mercado_pago_subscription_id",
            field=models.CharField(max_length=80, null=True, blank=True, unique=True),
        ),
    ]
