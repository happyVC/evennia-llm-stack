from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
        ("llmagent", "0007_memory_generation"),
    ]
    operations = [migrations.CreateModel(name="Plan", fields=[
        ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("revision", models.PositiveBigIntegerField(default=0)),
        ("goal_revision", models.PositiveBigIntegerField(default=0)),
        ("milestones", models.JSONField(default=list)),
        ("steps", models.JSONField(default=list)),
        ("commitments", models.JSONField(default=list)),
        ("blocked_reason", models.CharField(blank=True, max_length=400)),
        ("updated_at", models.DateTimeField(auto_now=True)),
        ("npc", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to="objects.objectdb")),
        ("source_request", models.ForeignKey(blank=True, null=True,
            on_delete=django.db.models.deletion.SET_NULL, to="llmagent.memorygenerationrequest")),
    ])]
