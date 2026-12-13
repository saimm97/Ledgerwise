from django.db import migrations, models
from django.db.models import OuterRef, Subquery

from finance.currencies import CURRENCY_CHOICES, CURRENCY_CODES


def fill_currency(apps, schema_editor):
    """Existing invoices were all billed in the company's currency; payments follow their invoice."""
    Invoice = apps.get_model("finance", "ProjectPaymentInvoice")
    Payment = apps.get_model("finance", "Payment")
    Company = apps.get_model("operations", "Company")
    for code in CURRENCY_CODES:
        Invoice.objects.filter(company__currency=code).update(currency=code)
    Payment.objects.filter(invoice__isnull=False).update(
        currency=Subquery(Invoice.objects.filter(pk=OuterRef("invoice_id")).values("currency")[:1])
    )


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0013_fill_blank_expense_currency"),
        ("operations", "0004_project_created_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectpaymentinvoice",
            name="currency",
            field=models.CharField(
                choices=CURRENCY_CHOICES, default="USD", max_length=3,
                help_text="The currency the client pays this invoice in.",
            ),
        ),
        migrations.RunPython(fill_currency, migrations.RunPython.noop),
    ]
