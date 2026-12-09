# Align the historical migration state with the callable model default.

from django.db import migrations, models

import llmagent.models


class Migration(migrations.Migration):
    dependencies = [
        ("llmagent", "0002_roleplaystate"),
    ]

    operations = [
        migrations.AlterField(
            model_name="llmagentprofile",
            name="allowed_intents",
            field=models.JSONField(blank=True, default=llmagent.models.default_allowed_intents),
        ),
    ]
