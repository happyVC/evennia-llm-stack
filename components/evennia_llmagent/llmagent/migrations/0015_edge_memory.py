import django.db.models.deletion
import django.utils.timezone
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("activity", "0002_rename_activity_ac_actor__2e7b3d_idx_activity_ac_actor_i_c25885_idx_and_more"),
        ("llmagent", "0014_scene_authority"),
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="MemoryEpoch",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("game_uid", models.CharField(db_index=True, max_length=96)),
                (
                    "epoch_uid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("active", "Active"),
                            ("sealed", "Sealed"),
                            ("archived", "Archived"),
                        ],
                        db_index=True,
                        default="active",
                        max_length=16,
                    ),
                ),
                ("reset_reason", models.CharField(blank=True, max_length=320)),
                (
                    "inherit_policy",
                    models.CharField(
                        choices=[
                            ("fresh", "Fresh"),
                            ("core_only", "Core only"),
                            ("selected", "Selected"),
                        ],
                        default="fresh",
                        max_length=16,
                    ),
                ),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("sealed_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "parent",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="branches",
                        to="llmagent.memoryepoch",
                    ),
                ),
            ],
            options={
                "ordering": ["game_uid", "-created_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="MemorySpace",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "owner_type",
                    models.CharField(
                        choices=[
                            ("npc", "NPC"),
                            ("faction", "Faction"),
                            ("party", "Party"),
                            ("account", "Account"),
                            ("public", "Public"),
                        ],
                        default="npc",
                        max_length=16,
                    ),
                ),
                ("owner_uid", models.CharField(max_length=96)),
                ("backend", models.CharField(default="hindsight", max_length=32)),
                (
                    "external_bank_id",
                    models.CharField(max_length=255, unique=True),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("active", "Active"),
                            ("sealed", "Sealed"),
                            ("error", "Error"),
                        ],
                        db_index=True,
                        default="active",
                        max_length=16,
                    ),
                ),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("sealed_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "epoch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="spaces",
                        to="llmagent.memoryepoch",
                    ),
                ),
                (
                    "owner_object",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="edge_memory_spaces",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={
                "ordering": ["epoch_id", "owner_type", "owner_uid"],
            },
        ),
        migrations.CreateModel(
            name="MemoryRetainOperation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "trigger",
                    models.CharField(db_index=True, default="sleep", max_length=32),
                ),
                ("document_id", models.CharField(max_length=160)),
                (
                    "operation_uuid",
                    models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
                ),
                ("payload", models.JSONField(blank=True, default=dict)),
                ("evidence_refs", models.JSONField(blank=True, default=list)),
                ("tags", models.JSONField(blank=True, default=list)),
                ("content_hash", models.CharField(max_length=64)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("waiting", "Waiting"),
                            ("retry", "Retry"),
                            ("committed", "Committed"),
                            ("failed", "Failed"),
                            ("cancelled", "Cancelled"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("attempts", models.PositiveIntegerField(default=0)),
                (
                    "due_at",
                    models.DateTimeField(
                        db_index=True,
                        default=django.utils.timezone.now,
                    ),
                ),
                (
                    "external_operation_id",
                    models.CharField(blank=True, max_length=160),
                ),
                ("backend_status", models.CharField(blank=True, max_length=64)),
                ("backend_trace", models.JSONField(blank=True, default=dict)),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "npc",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="edge_memory_retain_operations",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "space",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="retain_operations",
                        to="llmagent.memoryspace",
                    ),
                ),
            ],
            options={
                "ordering": ["due_at", "id"],
            },
        ),
        migrations.CreateModel(
            name="MemoryRecallTrace",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("purpose", models.CharField(default="agency", max_length=64)),
                ("query_hash", models.CharField(max_length=64)),
                ("query_preview", models.CharField(max_length=1000)),
                (
                    "query_timestamp",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("empty", "Empty"),
                            ("failed", "Failed"),
                            ("timed_out", "Timed out"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("max_tokens", models.PositiveIntegerField(default=800)),
                ("top_k", models.PositiveIntegerField(default=6)),
                ("result_count", models.PositiveIntegerField(default=0)),
                ("result_refs", models.JSONField(blank=True, default=list)),
                ("context_text", models.TextField(blank=True)),
                ("backend_trace", models.JSONField(blank=True, default=dict)),
                ("latency_ms", models.PositiveIntegerField(default=0)),
                ("injected_at", models.DateTimeField(blank=True, null=True)),
                ("attempts", models.PositiveIntegerField(default=0)),
                (
                    "due_at",
                    models.DateTimeField(
                        db_index=True,
                        default=django.utils.timezone.now,
                    ),
                ),
                (
                    "expires_at",
                    models.DateTimeField(blank=True, db_index=True, null=True),
                ),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "npc",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="edge_memory_recall_traces",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "space",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="recall_traces",
                        to="llmagent.memoryspace",
                    ),
                ),
            ],
            options={
                "ordering": ["due_at", "id"],
            },
        ),
        migrations.CreateModel(
            name="MemoryEvidenceClaim",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "evidence_kind",
                    models.CharField(
                        choices=[
                            ("receipt", "Observation receipt"),
                            ("activity", "Activity event"),
                        ],
                        max_length=16,
                    ),
                ),
                ("evidence_id", models.PositiveBigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "activity_event",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="edge_memory_evidence_claims",
                        to="activity.activityevent",
                    ),
                ),
                (
                    "receipt",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="memory_evidence_claims",
                        to="llmagent.rpobservationreceipt",
                    ),
                ),
                (
                    "operation",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="evidence_claims",
                        to="llmagent.memoryretainoperation",
                    ),
                ),
                (
                    "space",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="evidence_claims",
                        to="llmagent.memoryspace",
                    ),
                ),
            ],
            options={
                "ordering": ["operation_id", "id"],
            },
        ),
        migrations.AddIndex(
            model_name="memoryepoch",
            index=models.Index(
                fields=["game_uid", "status", "created_at"],
                name="llma_memepoch_game_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="memoryepoch",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "active")),
                fields=("game_uid",),
                name="llma_memepoch_game_active_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryspace",
            index=models.Index(
                fields=["epoch", "status", "owner_type"],
                name="llma_memspace_epoch_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryspace",
            index=models.Index(
                fields=["owner_object", "status"],
                name="llma_memspace_owner_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="memoryspace",
            constraint=models.UniqueConstraint(
                fields=("epoch", "owner_type", "owner_uid", "backend"),
                name="llma_memspace_address_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryretainoperation",
            index=models.Index(
                fields=["status", "due_at"],
                name="llma_memretain_due_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryretainoperation",
            index=models.Index(
                fields=["npc", "status"],
                name="llma_memretain_npc_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="memoryretainoperation",
            constraint=models.UniqueConstraint(
                fields=("space", "document_id"),
                name="llma_memretain_document_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryrecalltrace",
            index=models.Index(
                fields=["status", "due_at"],
                name="llma_memrecall_due_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryrecalltrace",
            index=models.Index(
                fields=["npc", "purpose", "created_at"],
                name="llma_memrecall_npc_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="memoryrecalltrace",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["pending", "running"])),
                fields=("space", "purpose", "query_hash"),
                name="llma_memrecall_singleflight_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="memoryevidenceclaim",
            index=models.Index(
                fields=["evidence_kind", "evidence_id"],
                name="llma_memevidence_ref_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="memoryevidenceclaim",
            constraint=models.UniqueConstraint(
                fields=("space", "evidence_kind", "evidence_id"),
                name="llma_memevidence_space_uniq",
            ),
        ),
    ]
