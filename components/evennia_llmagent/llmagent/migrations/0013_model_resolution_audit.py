from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("llmagent", "0012_model_registry"),
    ]

    operations = [
        migrations.AddField(
            model_name="rpdecisionlog",
            name="model_metadata",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="rpauthorityemission",
            name="model_metadata",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
