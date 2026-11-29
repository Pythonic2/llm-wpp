from django.db import migrations, models
import django.db.models.deletion


def link_unassigned_numbers(apps, schema_editor):
    from django.db.models import OuterRef, Subquery
    Unit = apps.get_model("saas", "BusinessUnit")
    Number = apps.get_model("saas", "WhatsAppNumber")
    default = Unit.objects.using(schema_editor.connection.alias).filter(
        company_id=OuterRef("company_id"), is_default=True,
    ).values("pk")[:1]
    Number.objects.using(schema_editor.connection.alias).filter(business_unit__isnull=True).update(
        business_unit_id=Subquery(default),
    )


class Migration(migrations.Migration):
    dependencies = [("saas", "0030_remove_old_billing_profile")]

    operations = [
        migrations.AlterField(
            model_name="billingcheckout", name="kind",
            field=models.CharField(choices=[("first_company", "Primeira empresa"),
                                             ("extra_company", "Empresa adicional"),
                                             ("extra_unit", "Unidade adicional"),
                                             ("extra_number", "Número adicional")], max_length=16),
        ),
        migrations.AddField(
            model_name="billingcheckout", name="business_unit",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.RESTRICT,
                                    related_name="billing_checkouts", to="saas.businessunit"),
        ),
        migrations.AddField(
            model_name="billingcheckout", name="unit_name",
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.RunPython(link_unassigned_numbers, migrations.RunPython.noop),
    ]
