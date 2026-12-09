# Initial reusable activity component schema.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="ActivityClock",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(default="default", max_length=64, unique=True)),
                ("current_second", models.IntegerField(db_index=True, default=28800)),
                ("last_real_tick_at", models.DateTimeField(blank=True, null=True)),
                ("speed", models.FloatField(default=1.0)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["key"]},
        ),
        migrations.CreateModel(
            name="ActiveActivity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("activity_key", models.CharField(db_index=True, max_length=64)),
                ("started_second", models.IntegerField(db_index=True)),
                ("due_second", models.IntegerField(db_index=True)),
                ("completed_second", models.IntegerField(blank=True, db_index=True, null=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("running", "Running"),
                            ("completed", "Completed"),
                            ("canceled", "Canceled"),
                            ("failed", "Failed"),
                        ],
                        db_index=True,
                        default="running",
                        max_length=32,
                    ),
                ),
                ("locks", models.JSONField(blank=True, default=list)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_actor_entries",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "location",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_location_entries",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "target",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_target_entries",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["due_second", "created_at"]},
        ),
        migrations.CreateModel(
            name="ActivityEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_type", models.CharField(db_index=True, max_length=64)),
                ("game_second", models.IntegerField(db_index=True)),
                ("body", models.TextField()),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("seen_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_actor_events",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "location",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_location_events",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "receiver",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_received_events",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "target",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="activity_target_events",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["-game_second", "-created_at"]},
        ),
        migrations.AddIndex(
            model_name="activeactivity",
            index=models.Index(fields=["actor", "status", "due_second"], name="activity_ac_actor__2e7b3d_idx"),
        ),
        migrations.AddIndex(
            model_name="activeactivity",
            index=models.Index(fields=["location", "status", "due_second"], name="activity_ac_locatio_00c64f_idx"),
        ),
        migrations.AddIndex(
            model_name="activeactivity",
            index=models.Index(fields=["activity_key", "status"], name="activity_ac_activi_126639_idx"),
        ),
        migrations.AddIndex(
            model_name="activityevent",
            index=models.Index(fields=["receiver", "seen_at"], name="activity_ev_receive_7356ce_idx"),
        ),
        migrations.AddIndex(
            model_name="activityevent",
            index=models.Index(fields=["actor", "game_second"], name="activity_ev_actor__073fba_idx"),
        ),
        migrations.AddIndex(
            model_name="activityevent",
            index=models.Index(fields=["location", "game_second"], name="activity_ev_locatio_285b3a_idx"),
        ),
    ]
