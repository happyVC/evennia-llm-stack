from django.db import migrations, models

import llmagent.models


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0016_llmpurposepolicy"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="llmagentprofile",
            name="api_key",
        ),
        migrations.RemoveField(
            model_name="llmagentprofile",
            name="provider_base_url",
        ),
        migrations.RemoveField(
            model_name="llmagentprofile",
            name="provider_model",
        ),
        migrations.AlterField(
            model_name="llmagentprofile",
            name="allowed_intents",
            field=models.JSONField(
                blank=True,
                default=llmagent.models.default_allowed_intents,
            ),
        ),
    ]
