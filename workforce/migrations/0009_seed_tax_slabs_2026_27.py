from decimal import Decimal
from django.db import migrations

# Salaried individual slabs, tax year 2026-27 (Finance Act 2026). Editable in the admin.
# Please have an accountant confirm these figures before real use.
SLABS = [
    (0, 0, 0),
    (600000, 0, 1),
    (1200000, 6000, 11),
    (2200000, 116000, 20),
    (3200000, 316000, 25),
    (4100000, 541000, 29),
    (5600000, 976000, 32),
    (7000000, 1424000, 35),
]


def seed(apps, schema_editor):
    TaxSlab = apps.get_model("workforce", "TaxSlab")
    if TaxSlab.objects.exists():
        return
    for lower, fixed, rate in SLABS:
        TaxSlab.objects.create(tax_year="2026-27", lower_bound=Decimal(lower),
                               fixed_tax=Decimal(fixed), rate=Decimal(rate))


class Migration(migrations.Migration):
    dependencies = [("workforce", "0008_payslip_lines_allowances_recoveries_tax_slabs")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
