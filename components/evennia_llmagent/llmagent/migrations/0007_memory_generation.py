# Generated for durable sleep-time memory consolidation.

from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0006_rpexperiencecandidate"),
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="MemoryEvidenceCursor",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("stream_key", models.CharField(default="activity", max_length=64)),
                ("last_committed_event_id", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="memory_evidence_cursors", to="objects.objectdb")),
            ],
        ),
        migrations.CreateModel(
            name="MemoryGenerationRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source", models.CharField(db_index=True, max_length=96)),
                ("source_ref", models.CharField(max_length=160)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("running", "Running"), ("ready", "Ready"), ("committed", "Committed"), ("review", "Review"), ("noop", "No memory"), ("retry", "Retry"), ("failed", "Failed"), ("cancelled", "Cancelled")], db_index=True, default="pending", max_length=16)),
                ("commit_policy", models.CharField(choices=[("confirmed", "Confirmed"), ("immediate", "Immediate")], default="confirmed", max_length=16)),
                ("commit_authorized_at", models.DateTimeField(blank=True, null=True)),
                ("evidence_start_event_id", models.PositiveBigIntegerField(default=1)),
                ("evidence_end_event_id", models.PositiveBigIntegerField(default=0)),
                ("evidence_event_ids", models.JSONField(blank=True, default=list)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("next_retry_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("prompt_version", models.CharField(default="memory.sleep.v1", max_length=64)),
                ("schema_version", models.CharField(default="llmstore.memory.generation.v1", max_length=64)),
                ("provider_model", models.CharField(blank=True, max_length=255)),
                ("result_json", models.JSONField(blank=True, default=dict)),
                ("committed_memory_ids", models.JSONField(blank=True, default=list)),
                ("dedupe_key", models.CharField(db_index=True, max_length=64)),
                ("error", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("queued_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="memory_generation_requests", to="objects.objectdb")),
            ],
            options={"ordering": ["queued_at", "id"]},
        ),
        migrations.AddConstraint(
            model_name="memoryevidencecursor",
            constraint=models.UniqueConstraint(fields=("npc", "stream_key"), name="llmagent_memory_cursor_unique"),
        ),
        migrations.AddConstraint(
            model_name="memorygenerationrequest",
            constraint=models.UniqueConstraint(fields=("npc", "source", "source_ref"), name="llmagent_memory_request_unique"),
        ),
        migrations.AddIndex(
            model_name="memorygenerationrequest",
            index=models.Index(fields=["status", "next_retry_at"], name="llmagent_memory_due_idx"),
        ),
        migrations.AddIndex(
            model_name="memorygenerationrequest",
            index=models.Index(fields=["npc", "status"], name="llmagent_memory_npc_idx"),
        ),
    ]
