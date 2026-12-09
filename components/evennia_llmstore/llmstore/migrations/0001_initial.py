# Initial reusable LLMStore schema.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("accounts", "0012_defaultaccount_alter_accountdb_id_account_bot_and_more"),
        ("objects", "0013_defaultobject_alter_objectdb_id_defaultcharacter_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="LLMStore",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("entry_type", models.CharField(db_index=True, max_length=32, choices=[
                    ("memory_event", "Memory event"),
                    ("memory_summary", "Memory summary"),
                    ("character_lore", "Character lore"),
                    ("manual_note", "Manual note"),
                    ("world_lore", "World lore"),
                    ("location_lore", "Location lore"),
                    ("faction_lore", "Faction lore"),
                    ("rule_lore", "Rule lore"),
                    ("system", "System"),
                ])),
                ("source_type", models.CharField(db_index=True, max_length=32, choices=[
                    ("observed", "Observed"),
                    ("authored", "Authored"),
                    ("inferred", "Inferred"),
                    ("imported", "Imported"),
                ])),
                ("status", models.CharField(db_index=True, default="active", max_length=32, choices=[
                    ("active", "Active"),
                    ("disabled", "Disabled"),
                    ("archived", "Archived"),
                ])),
                ("visibility", models.CharField(db_index=True, default="shared", max_length=32, choices=[
                    ("private", "Private"),
                    ("shared", "Shared"),
                    ("room", "Room"),
                    ("staff", "Staff"),
                    ("llm_only", "LLM only"),
                ])),
                ("scope", models.CharField(db_index=True, default="global", max_length=32, choices=[
                    ("global", "Global"),
                    ("account", "Account"),
                    ("character", "Character"),
                    ("npc", "NPC"),
                    ("room", "Room"),
                    ("area", "Area"),
                    ("faction", "Faction"),
                    ("conversation", "Conversation"),
                ])),
                ("title", models.CharField(blank=True, max_length=255)),
                ("body", models.TextField()),
                ("summary", models.TextField(blank=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("keys", models.JSONField(blank=True, default=list)),
                ("secondary_keys", models.JSONField(blank=True, default=list)),
                ("match_mode", models.CharField(default="any", max_length=32, choices=[
                    ("any", "Any"),
                    ("all", "All"),
                    ("regex", "Regex"),
                    ("semantic", "Semantic"),
                ])),
                ("always_on", models.BooleanField(db_index=True, default=False)),
                ("condition", models.JSONField(blank=True, default=dict)),
                ("priority", models.IntegerField(db_index=True, default=0)),
                ("importance", models.IntegerField(db_index=True, default=0)),
                ("confidence", models.FloatField(default=1.0)),
                ("token_estimate", models.IntegerField(default=0)),
                ("include_in_context", models.BooleanField(db_index=True, default=True)),
                ("insertion_mode", models.CharField(default="lore_block", max_length=32, choices=[
                    ("system_block", "System block"),
                    ("lore_block", "Lore block"),
                    ("memory_block", "Memory block"),
                    ("before_prompt", "Before prompt"),
                    ("after_prompt", "After prompt"),
                ])),
                ("insertion_depth", models.IntegerField(default=0)),
                ("conversation_id", models.CharField(blank=True, db_index=True, max_length=64)),
                ("turn_index", models.IntegerField(blank=True, null=True)),
                ("memory_state", models.CharField(db_index=True, default="raw", max_length=32, choices=[
                    ("raw", "Raw"),
                    ("summarized", "Summarized"),
                    ("pinned", "Pinned"),
                    ("superseded", "Superseded"),
                    ("forgotten", "Forgotten"),
                ])),
                ("content_hash", models.CharField(blank=True, db_index=True, max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("account", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="llmstore_entries", to="accounts.accountdb")),
                ("character", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="llmstore_character_entries", to="objects.objectdb")),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="llmstore_actor_entries", to="objects.objectdb")),
                ("target", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="llmstore_target_entries", to="objects.objectdb")),
                ("location", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="llmstore_location_entries", to="objects.objectdb")),
                ("parent", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="children", to="llmstore.llmstore")),
            ],
            options={
                "ordering": ["-priority", "-importance", "-created_at"],
            },
        ),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["entry_type", "status"], name="llmstore_ll_entry_t_cef551_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["scope", "status"], name="llmstore_ll_scope_40e0f1_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["include_in_context", "status"], name="llmstore_ll_include_fca906_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["character", "created_at"], name="llmstore_ll_charact_419467_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["target", "created_at"], name="llmstore_ll_target__772af3_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["location", "created_at"], name="llmstore_ll_locatio_bd97ec_idx")),
        migrations.AddIndex(model_name="llmstore", index=models.Index(fields=["conversation_id", "turn_index"], name="llmstore_ll_convers_363cad_idx")),
    ]
