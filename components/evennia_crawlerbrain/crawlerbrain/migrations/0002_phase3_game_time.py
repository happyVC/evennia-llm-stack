# Generated for V0.4.1 game-time plan execution.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("crawlerbrain", "0002_utility_profile_fields")]

    operations = [
        migrations.AddField(model_name="easynpcprofile", name="last_evaluated_second", field=models.IntegerField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name="easynpcprofile", name="plan_revision", field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name="easynpcprofile", name="resume_state", field=models.JSONField(blank=True, default=dict)),
    ]
