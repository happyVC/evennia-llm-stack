# Initial reusable CrawlerBrain schema.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="EasyNPCProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("behavior", models.CharField(db_index=True, default="wanderer", max_length=64)),
                ("current_goal", models.CharField(blank=True, max_length=64)),
                ("goal_stack", models.JSONField(blank=True, default=list)),
                ("pinned_directives", models.JSONField(blank=True, default=list)),
                ("last_action", models.TextField(blank=True)),
                ("last_error", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "npc",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="crawlerbrain_profile",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={
                "ordering": ["npc__db_key"],
            },
        ),
        migrations.AddIndex(
            model_name="easynpcprofile",
            index=models.Index(fields=["active", "behavior"], name="crawlerbra_active_b_4ee2dd_idx"),
        ),
    ]
