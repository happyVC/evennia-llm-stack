# Generated for V0.4.1 persistent RP wake scheduling.

from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0003_alter_llmagentprofile_allowed_intents"),
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="RPWakeRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("kind", models.CharField(choices=[("direct", "Direct"), ("event", "Event"), ("orient", "Orient"), ("reflection", "Reflection")], db_index=True, default="event", max_length=16)),
                ("priority", models.PositiveIntegerField(db_index=True, default=40)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("running", "Running"), ("succeeded", "Succeeded"), ("failed", "Failed"), ("cancelled", "Cancelled"), ("expired", "Expired")], db_index=True, default="pending", max_length=16)),
                ("event_ids", models.JSONField(blank=True, default=list)),
                ("input_text", models.TextField(blank=True)),
                ("dedupe_key", models.CharField(db_index=True, max_length=160)),
                ("context_revision", models.PositiveIntegerField(default=0)),
                ("scene_location_id", models.IntegerField(blank=True, null=True)),
                ("due_real_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("expires_real_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("error", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("queued_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rp_wake_actor_requests", to="objects.objectdb")),
                ("location", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rp_wake_location_requests", to="objects.objectdb")),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rp_wake_requests", to="objects.objectdb")),
            ],
            options={"ordering": ["-priority", "due_real_at", "queued_at"]},
        ),
        migrations.CreateModel(
            name="RPDecisionLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(default="direct_reply", max_length=32)),
                ("status", models.CharField(db_index=True, default="pending", max_length=16)),
                ("context_trace", models.TextField(blank=True)),
                ("parsed", models.JSONField(blank=True, default=dict)),
                ("applied", models.JSONField(blank=True, default=dict)),
                ("stale", models.BooleanField(default=False)),
                ("error", models.TextField(blank=True)),
                ("queue_seconds", models.FloatField(default=0.0)),
                ("total_seconds", models.FloatField(default=0.0)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rp_decision_logs", to="objects.objectdb")),
                ("request", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="decision_logs", to="llmagent.rpwakerequest")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="rpwakerequest", index=models.Index(fields=["status", "priority", "due_real_at"], name="llmagent_wake_queue_7b5f83_idx")),
        migrations.AddIndex(model_name="rpwakerequest", index=models.Index(fields=["npc", "status"], name="llmagent_wake_npc_71d3a4_idx")),
        migrations.AddIndex(model_name="rpdecisionlog", index=models.Index(fields=["npc", "created_at"], name="llmagent_log_npc_2a19a9_idx")),
    ]
