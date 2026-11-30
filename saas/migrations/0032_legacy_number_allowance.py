from django.db import migrations, models
from django.db.models import Q


def preserve_legacy_numbers(apps, schema_editor):
    Unit = apps.get_model("saas", "BusinessUnit")
    Number = apps.get_model("saas", "WhatsAppNumber")
    for unit in Unit.objects.using(schema_editor.connection.alias).filter(company__billing_status="legacy").iterator():
        numbers = Number.objects.using(schema_editor.connection.alias).filter(company_id=unit.company_id)
        if unit.is_default:
            numbers = numbers.filter(Q(business_unit_id=unit.pk) | Q(business_unit_id__isnull=True))
        else:
            numbers = numbers.filter(business_unit_id=unit.pk)
        Unit.objects.using(schema_editor.connection.alias).filter(pk=unit.pk).update(
            legacy_number_allowance=max(1 if unit.is_default else 0, numbers.count()),
        )


class Migration(migrations.Migration):
    dependencies = [("saas", "0031_paid_business_units")]
    operations = [
        migrations.AddField(
            model_name="businessunit", name="legacy_number_allowance",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(preserve_legacy_numbers, migrations.RunPython.noop),
    ]
