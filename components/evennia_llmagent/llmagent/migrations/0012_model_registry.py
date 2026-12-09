from django.db import migrations, models
import django.db.models.deletion
import django.core.validators


class Migration(migrations.Migration):

    dependencies = [
        ("llmagent", "0011_rp_authority_resolution_audit"),
    ]

    operations = [
        migrations.CreateModel(
            name="LLMProviderEndpoint",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "key",
                    models.CharField(
                        max_length=96,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Registry keys must use lowercase letters, numbers, dots, underscores, or hyphens.",
                                regex="^[a-z][a-z0-9_.-]{1,95}$",
                            )
                        ],
                    ),
                ),
                ("adapter_key", models.CharField(default="openai_compatible", max_length=64)),
                ("base_url", models.URLField()),
                ("credential_ref", models.CharField(blank=True, max_length=96)),
                ("timeout", models.FloatField(default=45.0)),
                ("options", models.JSONField(blank=True, default=dict)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["key"]},
        ),
        migrations.CreateModel(
            name="LLMRegistryChange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("object_type", models.CharField(db_index=True, max_length=32)),
                ("object_key", models.CharField(db_index=True, max_length=160)),
                ("before", models.JSONField(blank=True, default=dict)),
                ("after", models.JSONField(blank=True, default=dict)),
                ("actor_ref", models.CharField(blank=True, max_length=160)),
                ("source", models.CharField(db_index=True, default="api", max_length=32)),
                ("reason", models.CharField(blank=True, max_length=320)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={
                "ordering": ["-id"],
                "indexes": [
                    models.Index(
                        fields=["object_type", "object_key", "created_at"],
                        name="llma_registry_object_idx",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="LLMModelPreset",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "key",
                    models.CharField(
                        max_length=96,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Registry keys must use lowercase letters, numbers, dots, underscores, or hyphens.",
                                regex="^[a-z][a-z0-9_.-]{1,95}$",
                            )
                        ],
                    ),
                ),
                ("model", models.CharField(max_length=255)),
                ("temperature", models.FloatField(default=0.2)),
                ("max_tokens", models.PositiveIntegerField(default=1024)),
                ("top_p", models.FloatField(blank=True, null=True)),
                ("response_format", models.CharField(default="auto", max_length=24)),
                ("prompt_suffix", models.TextField(blank=True)),
                ("provider_options", models.JSONField(blank=True, default=dict)),
                ("capabilities", models.JSONField(blank=True, default=list)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "endpoint",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="model_presets",
                        to="llmagent.llmproviderendpoint",
                    ),
                ),
            ],
            options={"ordering": ["key"]},
        ),
        migrations.CreateModel(
            name="LLMTaskRoute",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "purpose",
                    models.CharField(
                        max_length=96,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Registry keys must use lowercase letters, numbers, dots, underscores, or hyphens.",
                                regex="^[a-z][a-z0-9_.-]{1,95}$",
                            )
                        ],
                    ),
                ),
                ("parameters", models.JSONField(blank=True, default=dict)),
                ("fallback_preset_keys", models.JSONField(blank=True, default=list)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "preset",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="task_routes",
                        to="llmagent.llmmodelpreset",
                    ),
                ),
            ],
            options={"ordering": ["purpose"]},
        ),
        migrations.CreateModel(
            name="LLMProfileRouteOverride",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "purpose",
                    models.CharField(
                        max_length=96,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Registry keys must use lowercase letters, numbers, dots, underscores, or hyphens.",
                                regex="^[a-z][a-z0-9_.-]{1,95}$",
                            )
                        ],
                    ),
                ),
                ("parameters", models.JSONField(blank=True, default=dict)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "preset",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="profile_overrides",
                        to="llmagent.llmmodelpreset",
                    ),
                ),
                (
                    "profile",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="route_overrides",
                        to="llmagent.llmagentprofile",
                    ),
                ),
            ],
            options={
                "ordering": ["profile_id", "purpose"],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("profile", "purpose"),
                        name="llma_profile_route_unique",
                    )
                ],
            },
        ),
    ]
