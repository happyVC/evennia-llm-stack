# Generated for V0.4.1 RP commitments.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0004_rpwake_and_decision_log"),
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="RPCommitment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action_id", models.CharField(db_index=True, max_length=96)),
                ("summary", models.CharField(max_length=320)),
                ("earliest_second", models.IntegerField(db_index=True, default=0)),
                ("due_second", models.IntegerField(blank=True, db_index=True, null=True)),
                ("priority", models.PositiveIntegerField(db_index=True, default=70)),
                ("hard_anchor", models.BooleanField(default=False)),
                ("interruptible", models.BooleanField(default=True)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("active", "Active"), ("fulfilled", "Fulfilled"), ("broken", "Broken"), ("cancelled", "Cancelled")], db_index=True, default="pending", max_length=16)),
                ("source_revision", models.PositiveIntegerField(default=0)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("fulfilled_second", models.IntegerField(blank=True, null=True)),
                ("broken_second", models.IntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("npc", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rp_commitments", to="objects.objectdb")),
                ("target", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rp_commitments_targeted", to="objects.objectdb")),
            ],
            options={"ordering": ["-priority", "due_second", "created_at"]},
        ),
        migrations.AddIndex(model_name="rpcommitment", index=models.Index(fields=["npc", "status", "due_second"], name="llmagent_commit_due_9c55ea_idx")),
    ]
