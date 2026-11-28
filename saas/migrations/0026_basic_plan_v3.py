from decimal import Decimal

from django.db import migrations


def create_plan(apps, schema_editor):
    PlanVersion = apps.get_model("saas", "PlanVersion")
    PlanVersion.objects.get_or_create(
        code="basic", version=3,
        defaults={
            "name": "Básico", "included_business_units": 1,
            "included_whatsapp_numbers": 1,
            "first_company_monthly_price": Decimal("149.90"),
            "extra_company_monthly_price": Decimal("89.90"),
            "additional_whatsapp_monthly_price": Decimal("29.90"),
        },
    )


class Migration(migrations.Migration):
    dependencies = [("saas", "0025_billing_cancellation")]
    operations = [migrations.RunPython(create_plan, migrations.RunPython.noop)]
