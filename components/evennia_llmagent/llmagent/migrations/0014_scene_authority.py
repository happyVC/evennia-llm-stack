import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("llmagent", "0013_model_resolution_audit"),
    ]

    operations = [
        migrations.CreateModel(
            name="RPAudienceEmission",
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
                ("view_hash", models.CharField(max_length=64)),
                ("observation_view", models.JSONField(blank=True, default=dict)),
                ("text", models.TextField(blank=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("fallback", "Deterministic fallback"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("renderer_kind", models.CharField(default="llm", max_length=24)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("model_metadata", models.JSONField(blank=True, default=dict)),
                ("validation_stage", models.CharField(default="pending", max_length=32)),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["beat_id", "id"]},
        ),
        migrations.CreateModel(
            name="RPObservationReceipt",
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
                ("view_hash", models.CharField(max_length=64)),
                ("fact_refs", models.JSONField(blank=True, default=list)),
                ("observation_view", models.JSONField(blank=True, default=dict)),
                ("modalities", models.JSONField(blank=True, default=list)),
                ("identified_entities", models.JSONField(blank=True, default=list)),
                ("redactions", models.JSONField(blank=True, default=list)),
                ("emission_text", models.TextField(blank=True)),
                (
                    "delivery_status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("delivered", "Delivered"),
                            ("replay_pending", "Replay pending"),
                            ("failed", "Failed"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=24,
                    ),
                ),
                ("delivery_attempts", models.PositiveIntegerField(default=0)),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("delivered_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["beat_id", "observer_id"]},
        ),
        migrations.CreateModel(
            name="RPScene",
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
                ("schema_version", models.CharField(default="rp.scene.v1", max_length=32)),
                (
                    "scene_kind",
                    models.CharField(db_index=True, default="roleplay", max_length=64),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("active", "Active"),
                            ("closing", "Closing"),
                            ("closed", "Closed"),
                            ("interrupted", "Interrupted"),
                        ],
                        db_index=True,
                        default="active",
                        max_length=16,
                    ),
                ),
                ("revision", models.PositiveBigIntegerField(default=1)),
                ("input_seq", models.PositiveBigIntegerField(default=0)),
                ("current_beat_index", models.PositiveIntegerField(default=0)),
                ("director_profile_key", models.CharField(blank=True, max_length=96)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["-id"]},
        ),
        migrations.CreateModel(
            name="RPSceneInput",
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
                ("input_seq", models.PositiveBigIntegerField()),
                ("membership_revision", models.PositiveBigIntegerField(default=0)),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("speech", "Speech"),
                            ("action", "Action"),
                            ("composite", "Speech and action"),
                            ("pass", "Pass"),
                            ("system", "System"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "source",
                    models.CharField(
                        choices=[
                            ("player", "Player"),
                            ("llm", "LLM"),
                            ("script", "Script"),
                            ("agency", "Agency"),
                        ],
                        default="player",
                        max_length=16,
                    ),
                ),
                ("speech", models.TextField(blank=True)),
                ("action_id", models.CharField(blank=True, max_length=96)),
                ("target_ids", models.JSONField(blank=True, default=list)),
                ("params", models.JSONField(blank=True, default=dict)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("locked", "Locked"),
                            ("resolved", "Resolved"),
                            ("rejected", "Rejected"),
                            ("stale", "Stale"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["scene_id", "input_seq"]},
        ),
        migrations.CreateModel(
            name="RPSceneInvitation",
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
                    "role",
                    models.CharField(
                        choices=[("actor", "Actor"), ("observer", "Observer")],
                        default="actor",
                        max_length=16,
                    ),
                ),
                (
                    "presence",
                    models.CharField(
                        choices=[
                            ("local", "Local"),
                            ("remote", "Remote"),
                            ("hidden", "Hidden"),
                        ],
                        default="local",
                        max_length=16,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("accepted", "Accepted"),
                            ("declined", "Declined"),
                            ("revoked", "Revoked"),
                            ("expired", "Expired"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("expected_revision", models.PositiveBigIntegerField(default=0)),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("responded_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={"ordering": ["-id"]},
        ),
        migrations.CreateModel(
            name="RPSceneMember",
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
                    "role",
                    models.CharField(
                        choices=[("actor", "Actor"), ("observer", "Observer")],
                        default="actor",
                        max_length=16,
                    ),
                ),
                (
                    "presence",
                    models.CharField(
                        choices=[
                            ("local", "Local"),
                            ("remote", "Remote"),
                            ("hidden", "Hidden"),
                        ],
                        default="local",
                        max_length=16,
                    ),
                ),
                ("can_submit", models.BooleanField(default=True)),
                ("joined_revision", models.PositiveBigIntegerField(default=1)),
                ("joined_input_seq", models.PositiveBigIntegerField(default=0)),
                ("eligible_beat_index", models.PositiveIntegerField(default=1)),
                ("left_revision", models.PositiveBigIntegerField(blank=True, null=True)),
                ("active", models.BooleanField(db_index=True, default=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("joined_at", models.DateTimeField(auto_now_add=True)),
                ("left_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["scene_id", "id"]},
        ),
        migrations.CreateModel(
            name="RPSceneProposalRequest",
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
                ("expected_scene_revision", models.PositiveBigIntegerField(default=0)),
                ("expected_membership_revision", models.PositiveBigIntegerField(default=0)),
                ("observation_view", models.JSONField(blank=True, default=dict)),
                ("view_hash", models.CharField(blank=True, max_length=64)),
                ("allowed_action_ids", models.JSONField(blank=True, default=list)),
                ("allowed_target_ids", models.JSONField(blank=True, default=list)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("running", "Running"),
                            ("succeeded", "Succeeded"),
                            ("failed", "Failed"),
                            ("stale", "Stale"),
                            ("timed_out", "Timed out"),
                            ("interrupted", "Interrupted"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("due_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("idempotency_key", models.CharField(max_length=160, unique=True)),
                ("raw_response", models.TextField(blank=True)),
                ("parsed", models.JSONField(blank=True, default=dict)),
                ("model_metadata", models.JSONField(blank=True, default=dict)),
                ("error", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["due_at", "id"]},
        ),
        migrations.AlterModelOptions(
            name="rpbeat",
            options={"ordering": ["scene_id", "session_id", "beat_index"]},
        ),
        migrations.RemoveConstraint(
            model_name="rpbeat",
            name="llma_rpbeat_idx_uniq",
        ),
        migrations.AddField(
            model_name="rpbeat",
            name="membership_revision",
            field=models.PositiveBigIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="rpresolution",
            name="canonical_facts",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AlterField(
            model_name="rpbeat",
            name="session",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_beats",
                to="llmagent.conversationsession",
            ),
        ),
        migrations.AlterField(
            model_name="rpproposal",
            name="proposal_type",
            field=models.CharField(
                choices=[
                    ("speech", "Speech"),
                    ("action", "Action"),
                    ("composite", "Speech and action"),
                    ("reaction", "Reaction"),
                    ("pass", "Pass"),
                ],
                default="speech",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="rpaudienceemission",
            name="beat",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="audience_emissions",
                to="llmagent.rpbeat",
            ),
        ),
        migrations.AddField(
            model_name="rpobservationreceipt",
            name="beat",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="observation_receipts",
                to="llmagent.rpbeat",
            ),
        ),
        migrations.AddField(
            model_name="rpobservationreceipt",
            name="emission",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="receipts",
                to="llmagent.rpaudienceemission",
            ),
        ),
        migrations.AddField(
            model_name="rpobservationreceipt",
            name="observer",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_observation_receipts",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpscene",
            name="scope_object",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_scenes_scoped",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpscene",
            name="source_session",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="scene_authority_scenes",
                to="llmagent.conversationsession",
            ),
        ),
        migrations.AddField(
            model_name="rpbeat",
            name="scene",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="beats",
                to="llmagent.rpscene",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpbeat",
            constraint=models.UniqueConstraint(
                condition=models.Q(session__isnull=False),
                fields=("session", "beat_index"),
                name="llma_rpbeat_sess_idx_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpbeat",
            constraint=models.UniqueConstraint(
                condition=models.Q(scene__isnull=False),
                fields=("scene", "beat_index"),
                name="llma_rpbeat_scene_idx_uniq",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinput",
            name="actor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_scene_inputs",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinput",
            name="beat",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="scene_inputs",
                to="llmagent.rpbeat",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinput",
            name="scene",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="inputs",
                to="llmagent.rpscene",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinvitation",
            name="invitee",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_scene_invitations_received",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinvitation",
            name="inviter",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="rp_scene_invitations_sent",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneinvitation",
            name="scene",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="invitations",
                to="llmagent.rpscene",
            ),
        ),
        migrations.AddField(
            model_name="rpscenemember",
            name="object",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_scene_memberships",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpscenemember",
            name="scene",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="members",
                to="llmagent.rpscene",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneproposalrequest",
            name="actor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="rp_scene_proposal_requests",
                to="objects.objectdb",
            ),
        ),
        migrations.AddField(
            model_name="rpsceneproposalrequest",
            name="beat",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="proposal_requests",
                to="llmagent.rpbeat",
            ),
        ),
        migrations.AddIndex(
            model_name="rpaudienceemission",
            index=models.Index(
                fields=["status", "created_at"],
                name="llma_scene_emit_status_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpaudienceemission",
            constraint=models.UniqueConstraint(
                fields=("beat", "view_hash"),
                name="llma_scene_emission_view_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="rpobservationreceipt",
            index=models.Index(
                fields=["observer", "delivery_status", "created_at"],
                name="llma_scene_receipt_due_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpobservationreceipt",
            constraint=models.UniqueConstraint(
                fields=("beat", "observer"),
                name="llma_scene_receipt_observer_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="rpscene",
            index=models.Index(
                fields=["status", "scene_kind", "created_at"],
                name="llma_scene_active_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpscene",
            constraint=models.UniqueConstraint(
                condition=models.Q(status="active"),
                fields=("scope_object", "scene_kind"),
                name="llma_scene_scope_active_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="rpsceneinput",
            index=models.Index(
                fields=["beat", "status", "input_seq"],
                name="llma_scene_input_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpsceneinput",
            constraint=models.UniqueConstraint(
                fields=("scene", "input_seq"),
                name="llma_scene_input_seq_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpsceneinput",
            constraint=models.UniqueConstraint(
                fields=("beat", "actor"),
                name="llma_scene_input_actor_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="rpsceneinvitation",
            index=models.Index(
                fields=["scene", "status", "expires_at"],
                name="llma_scene_invite_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="rpscenemember",
            index=models.Index(
                fields=["scene", "active", "role"],
                name="llma_scene_member_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpscenemember",
            constraint=models.UniqueConstraint(
                fields=("scene", "object"),
                name="llma_scene_member_uniq",
            ),
        ),
        migrations.AddIndex(
            model_name="rpsceneproposalrequest",
            index=models.Index(
                fields=["status", "due_at"],
                name="llma_scene_prop_due_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="rpsceneproposalrequest",
            index=models.Index(
                fields=["beat", "status"],
                name="llma_scene_prop_beat_idx",
            ),
        ),
    ]
