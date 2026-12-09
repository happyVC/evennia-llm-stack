import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("llmagent", "0015_edge_memory"),
    ]

    operations = [
        migrations.CreateModel(
            name="LLMPurposePolicy",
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
                    "purpose",
                    models.CharField(
                        max_length=96,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                message=(
                                    "Registry keys must use lowercase letters, numbers, "
                                    "dots, underscores, or hyphens."
                                ),
                                regex="^[a-z][a-z0-9_.-]{1,95}$",
                            )
                        ],
                    ),
                ),
                ("temperature", models.FloatField(blank=True, null=True)),
                ("max_tokens", models.PositiveIntegerField(blank=True, null=True)),
                ("work_class", models.CharField(blank=True, max_length=96)),
                ("parallel_group", models.CharField(blank=True, max_length=96)),
                ("priority", models.IntegerField(blank=True, null=True)),
                ("queue_deadline_seconds", models.FloatField(blank=True, null=True)),
                ("total_deadline_seconds", models.FloatField(blank=True, null=True)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["purpose"]},
        ),
    ]
