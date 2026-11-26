from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0022_plan_pricing")]

    operations = [
        migrations.AddField(
            model_name="order", name="customer_notice_status",
            field=models.CharField(
                max_length=12, default="not_sent",
                choices=[
                    ("not_sent", "Não enviado"), ("sending", "Enviando"),
                    ("sent", "Enviado"), ("failed", "Falhou"),
                    ("blocked", "Janela fechada"), ("unknown", "Resultado incerto"),
                ],
            ),
        ),
        migrations.AddField(
            model_name="order", name="customer_notice_error",
            field=models.CharField(max_length=200, blank=True),
        ),
        migrations.AddField(
            model_name="order", name="customer_notice_sent_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
    ]
