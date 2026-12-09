# Generated for V0.4.1 evidence-backed experience candidates.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0005_rpcommitment"),
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="RPExperienceCandidate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("summary", models.CharField(max_length=480)),
                ("evidence_event_ids", models.JSONField(blank=True, default=list)),
                ("status", models.CharField(choices=[("candidate", "Candidate"), ("promoted", "Promoted"), ("rejected", "Rejected")], db_index=True, default="candidate", max_length=16)),
                ("source_revision", models.PositiveIntegerField(default=0)),
                ("promoted_memory_id", models.IntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rp_experience_candidates", to="objects.objectdb")),
                ("target", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rp_experience_candidate_targets", to="objects.objectdb")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(model_name="rpexperiencecandidate", index=models.Index(fields=["npc", "status", "created_at"], name="llmagent_experience_6d936a_idx")),
    ]
