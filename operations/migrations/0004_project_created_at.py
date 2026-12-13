import datetime

import django.utils.timezone
from django.db import migrations, models


def backfill_created_at(apps, schema_editor):
    """Projects that existed before this field get the day they started, when it is known and in the past,
    so their history filter does not begin on the day of the upgrade."""
    Project = apps.get_model("operations", "Project")
    now = django.utils.timezone.now()
    for project in Project.objects.filter(start_date__isnull=False):
        started = datetime.datetime.combine(project.start_date, datetime.time(0, 0), tzinfo=datetime.timezone.utc)
        if started < now:
            Project.objects.filter(pk=project.pk).update(created_at=started)


class Migration(migrations.Migration):

    dependencies = [
        ("operations", "0003_project_hr_permissions"),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.RunPython(backfill_created_at, migrations.RunPython.noop),
    ]
