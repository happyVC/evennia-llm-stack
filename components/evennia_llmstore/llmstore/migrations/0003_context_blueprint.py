from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("llmstore", "0002_active_content_hash_unique")]

    operations = [
        migrations.CreateModel(
            name="ContextBlueprint",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("purpose", models.CharField(db_index=True, max_length=96, unique=True)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("token_budget", models.PositiveIntegerField(default=0)),
                ("providers", models.JSONField(blank=True, default=list)),
                ("system_prompt", models.TextField(blank=True)),
                ("prompt_prefix", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("revision", models.PositiveBigIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["purpose"]},
        ),
        migrations.CreateModel(
            name="ContextBlueprintChange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("purpose", models.CharField(db_index=True, max_length=96)),
                ("revision", models.PositiveBigIntegerField()),
                ("before", models.JSONField(blank=True, default=dict)),
                ("after", models.JSONField(blank=True, default=dict)),
                ("actor_ref", models.CharField(blank=True, max_length=255)),
                ("reason", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "blueprint",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="changes",
                        to="llmstore.contextblueprint",
                    ),
                ),
            ],
            options={"ordering": ["-created_at", "-id"]},
        ),
    ]
