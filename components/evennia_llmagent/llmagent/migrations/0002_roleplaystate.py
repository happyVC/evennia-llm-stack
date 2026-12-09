# Generated for V0.4.1 RP state.

from django.db import migrations, models
import django.db.models.deletion


def create_roleplay_states(apps, schema_editor):
    profile_model = apps.get_model("llmagent", "LLMAgentProfile")
    state_model = apps.get_model("llmagent", "RoleplayState")
    for profile in profile_model.objects.all().only("npc_id"):
        state_model.objects.get_or_create(npc_id=profile.npc_id)


def remove_roleplay_states(apps, schema_editor):
    # State rows are harmless if code is rolled back. Never delete user RP data.
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0001_initial"),
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="RoleplayState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "activation",
                    models.CharField(
                        choices=[("hot", "Hot"), ("warm", "Warm"), ("cold", "Cold")],
                        db_index=True,
                        default="cold",
                        max_length=16,
                    ),
                ),
                ("scene_goal", models.CharField(blank=True, max_length=320)),
                ("stance", models.CharField(blank=True, max_length=80)),
                ("preferred_tags", models.JSONField(blank=True, default=list)),
                ("avoid_tags", models.JSONField(blank=True, default=list)),
                ("open_threads", models.JSONField(blank=True, default=list)),
                ("interrupt_triggers", models.JSONField(blank=True, default=list)),
                ("scene_summary", models.TextField(blank=True)),
                ("intent_expires_second", models.IntegerField(blank=True, db_index=True, null=True)),
                ("pending_salience", models.PositiveIntegerField(default=0)),
                ("revision", models.PositiveIntegerField(default=0)),
                ("last_llm_second", models.IntegerField(blank=True, null=True)),
                ("last_player_seen_second", models.IntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "attention_target",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="roleplay_attention_entries",
                        to="objects.objectdb",
                    ),
                ),
                (
                    "npc",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="roleplay_state",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={"ordering": ["npc__db_key"]},
        ),
        migrations.AddIndex(
            model_name="roleplaystate",
            index=models.Index(fields=["activation", "intent_expires_second"], name="llmagent_rp_active_1864e2_idx"),
        ),
        migrations.RunPython(create_roleplay_states, remove_roleplay_states),
    ]
