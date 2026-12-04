from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0036_asaas_only")]

    operations = [
        migrations.AddField(
            model_name="billingcheckout", name="payment_method",
            field=models.CharField(choices=[("credit_card", "Cartão de crédito"), ("pix", "Pix mensal")], default="credit_card", max_length=12),
        ),
        migrations.AddField(
            model_name="billingcheckout", name="asaas_customer_id",
            field=models.CharField(blank=True, max_length=80),
        ),
    ]
