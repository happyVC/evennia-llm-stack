from django.db import migrations, models
from django.db.models import Count, Q


def report_active_hash_conflicts(apps, schema_editor):
    store = apps.get_model("llmstore", "LLMStore")
    conflicts = list(
        store.objects.filter(status="active")
        .exclude(content_hash="")
        .values("content_hash")
        .annotate(total=Count("id"))
        .filter(total__gt=1)
        .order_by("content_hash")[:10]
    )
    if conflicts:
        samples = ", ".join(
            f"{row['content_hash'][:12]}... x{row['total']}" for row in conflicts
        )
        raise RuntimeError(
            "Cannot add llmstore active content-hash uniqueness: existing active "
            f"conflicts were found ({samples}). Archive or merge duplicates, then rerun migrate."
        )


class Migration(migrations.Migration):
    dependencies = [("llmstore", "0001_initial")]

    operations = [
        migrations.RunPython(report_active_hash_conflicts, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="llmstore",
            constraint=models.UniqueConstraint(
                fields=("content_hash",),
                condition=Q(status="active") & ~Q(content_hash=""),
                name="llmstore_active_content_hash_unique",
            ),
        ),
    ]
