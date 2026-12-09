from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("llmagent", "0010_rp_authority_state_patch"),
    ]

    operations = [
        migrations.AddField(
            model_name="rpresolution",
            name="snapshot_before",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="rpresolution",
            name="snapshot_after",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="rpresolution",
            name="state_revisions",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AlterField(
            model_name="rpresolution",
            name="state_patch",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddConstraint(
            model_name="rpproposal",
            constraint=models.UniqueConstraint(
                fields=("beat", "actor"),
                name="llma_rpproposal_actor_uniq",
            ),
        ),
    ]
