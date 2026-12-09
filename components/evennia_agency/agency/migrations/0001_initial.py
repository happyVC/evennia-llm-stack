import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="Motive",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=96)),
                ("text", models.TextField()),
                ("priority", models.PositiveSmallIntegerField(db_index=True, default=50)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("active", "Active"),
                            ("dormant", "Dormant"),
                            ("resolved", "Resolved"),
                            ("abandoned", "Abandoned"),
                        ],
                        db_index=True,
                        default="active",
                        max_length=16,
                    ),
                ),
                ("source", models.CharField(default="builder", max_length=32)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "npc",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="agency_motives",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["npc_id", "-priority", "id"]},
        ),
        migrations.CreateModel(
            name="AgencyProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("goal_candidate_key", models.CharField(blank=True, max_length=96)),
                ("goal_text", models.TextField(blank=True)),
                (
                    "goal_status",
                    models.CharField(
                        choices=[
                            ("empty", "Empty"),
                            ("active", "Active"),
                            ("completed", "Completed"),
                            ("abandoned", "Abandoned"),
                            ("blocked", "Blocked"),
                        ],
                        db_index=True,
                        default="empty",
                        max_length=16,
                    ),
                ),
                ("goal_revision", models.PositiveBigIntegerField(default=0)),
                ("checker_key", models.CharField(blank=True, max_length=96)),
                ("checker_args", models.JSONField(blank=True, default=dict)),
                ("last_check_truth", models.CharField(default="unknown", max_length=16)),
                ("last_check_evidence", models.TextField(blank=True)),
                ("last_outcome", models.JSONField(blank=True, default=dict)),
                ("next_review_game_second", models.IntegerField(db_index=True, default=0)),
                ("consecutive_failures", models.PositiveIntegerField(default=0)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "current_motive",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="selected_profiles",
                        to="agency.motive",
                    ),
                ),
                (
                    "npc",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="agency_profile",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["npc__db_key"]},
        ),
        migrations.CreateModel(
            name="AgencyDecisionLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("expected_revision", models.PositiveBigIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("interrupted", "Interrupted"),
                            ("timed_out", "Timed out"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("priority", models.PositiveSmallIntegerField(db_index=True, default=60)),
                ("reason", models.CharField(blank=True, max_length=160)),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("due_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("raw_response", models.TextField(blank=True)),
                ("parsed", models.JSONField(blank=True, default=dict)),
                ("action_id", models.CharField(blank=True, max_length=96)),
                ("speech", models.TextField(blank=True)),
                ("goal_op", models.CharField(blank=True, max_length=16)),
                ("new_goal_candidate_key", models.CharField(blank=True, max_length=96)),
                (
                    "outcome_status",
                    models.CharField(
                        choices=[
                            ("none", "None"),
                            ("started", "Started"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("interrupted", "Interrupted"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="none",
                        max_length=16,
                    ),
                ),
                ("outcome", models.JSONField(blank=True, default=dict)),
                ("activity_event_ids", models.JSONField(blank=True, default=list)),
                ("model_metadata", models.JSONField(blank=True, default=dict)),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "motive",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="decisions",
                        to="agency.motive",
                    ),
                ),
                (
                    "profile",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="decisions",
                        to="agency.agencyprofile",
                    ),
                ),
                (
                    "target",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="agency_decision_targets",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["-created_at", "-id"]},
        ),
        migrations.AddConstraint(
            model_name="motive",
            constraint=models.UniqueConstraint(fields=("npc", "key"), name="agency_motive_npc_key_uniq"),
        ),
        migrations.AddIndex(
            model_name="motive",
            index=models.Index(fields=["npc", "status", "priority"], name="agency_motive_active_idx"),
        ),
        migrations.AddIndex(
            model_name="agencyprofile",
            index=models.Index(
                fields=["active", "goal_status", "next_review_game_second"],
                name="agency_profile_due_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="agencydecisionlog",
            constraint=models.UniqueConstraint(
                condition=Q(("status__in", ["pending", "running"])),
                fields=("profile",),
                name="agency_decision_singleflight_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="agencydecisionlog",
            index=models.Index(fields=["status", "priority", "due_at"], name="agency_decision_due_idx"),
        ),
        migrations.AddIndex(
            model_name="agencydecisionlog",
            index=models.Index(fields=["profile", "status"], name="agency_decision_prof_idx"),
        ),
    ]
