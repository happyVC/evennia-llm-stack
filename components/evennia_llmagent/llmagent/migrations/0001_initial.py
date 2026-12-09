# Initial reusable LLM agent component schema.

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("objects", "0004_auto_20150118_1622"),
    ]

    operations = [
        migrations.CreateModel(
            name="LLMAgentProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("persona", models.TextField()),
                ("provider_base_url", models.URLField(default="http://127.0.0.1:1234/v1")),
                ("provider_model", models.CharField(default="google/gemma-4-26b-a4b-qat", max_length=255)),
                ("api_key", models.CharField(blank=True, default="lm-studio", max_length=255)),
                ("temperature", models.FloatField(default=0.4)),
                ("max_tokens", models.IntegerField(default=220)),
                (
                    "allowed_intents",
                    models.JSONField(
                        blank=True,
                        default=["say", "sayto", "remember", "start_activity", "pin_easy", "none"],
                    ),
                ),
                ("cooldown_seconds", models.IntegerField(default=0)),
                ("last_error", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "npc",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="llmagent_profile",
                        to="objects.objectdb",
                    ),
                ),
            ],
            options={
                "ordering": ["npc__db_key"],
            },
        ),
    ]
