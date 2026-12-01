from django.db import migrations, models


def preserve_existing_order_alerts(apps, schema_editor):
    Company = apps.get_model("saas", "Company")
    Company.objects.using(schema_editor.connection.alias).exclude(
        hot_lead_notification_phone="",
    ).update(order_notifications_enabled=True)


class Migration(migrations.Migration):
    dependencies = [("saas", "0032_legacy_number_allowance")]

    operations = [
        migrations.AddField(
            model_name="company",
            name="order_notifications_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="company",
            name="hot_lead_notification_phone",
            field=models.CharField(
                blank=True,
                help_text="WhatsApp que recebe alertas de conversas quentes e pedidos, com DDI e DDD",
                max_length=32,
            ),
        ),
        migrations.RunPython(preserve_existing_order_alerts, migrations.RunPython.noop),
    ]
