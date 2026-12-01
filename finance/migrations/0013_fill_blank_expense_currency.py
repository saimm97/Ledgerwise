from django.db import migrations
from django.db.models import OuterRef, Subquery


def fill_blank_currency(apps, schema_editor):
    """Expenses submitted through the form used to be saved with no currency; give them the company's."""
    Expense = apps.get_model("finance", "Expense")
    Company = apps.get_model("operations", "Company")
    Expense.objects.filter(currency="").update(
        currency=Subquery(Company.objects.filter(pk=OuterRef("company_id")).values("currency")[:1])
    )


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0012_alter_projectpaymentinvoice_description"),
        ("operations", "0002_initial"),
    ]

    operations = [
        migrations.RunPython(fill_blank_currency, migrations.RunPython.noop),
    ]
