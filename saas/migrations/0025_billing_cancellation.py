from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("saas", "0024_ai_usage_event")]

    operations = [
        migrations.AddField(model_name="billingcheckout", name="cancel_requested_at", field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name="billingcheckout", name="cancel_confirmed_at", field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name="billingcheckout", name="cancel_access_until", field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name="billingcheckout", name="cancel_error", field=models.CharField(max_length=200, blank=True)),
    ]
