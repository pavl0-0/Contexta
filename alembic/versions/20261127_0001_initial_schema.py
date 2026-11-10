"""Initial PostgreSQL 16 schema for Contexta (13 tables, 13 native ENUMs, partial unique indexes).

Revision ID: 20261127_0001
Revises:
Create Date: 2026-11-27 15:10:00+00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261127_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Native PostgreSQL ENUM definitions
user_role_enum = postgresql.ENUM("user", "admin", name="user_role_enum", create_type=False)
subscription_tier_enum = postgresql.ENUM(
    "free", "pro", name="subscription_tier_enum", create_type=False
)
device_status_enum = postgresql.ENUM(
    "active", "blocked", "revoked", name="device_status_enum", create_type=False
)
notification_policy_enum = postgresql.ENUM(
    "silent", "normal", "urgent_only", name="notification_policy_enum", create_type=False
)
task_status_enum = postgresql.ENUM(
    "todo", "in_progress", "done", "cancelled", name="task_status_enum", create_type=False
)
task_priority_enum = postgresql.ENUM(
    "low", "medium", "high", "urgent", name="task_priority_enum", create_type=False
)
change_source_enum = postgresql.ENUM(
    "voice", "device", "web", "mobile", "sync", name="change_source_enum", create_type=False
)
intent_type_enum = postgresql.ENUM(
    "create_task",
    "update_task",
    "reschedule_task",
    "complete_task",
    "delete_task",
    "switch_profile",
    name="intent_type_enum",
    create_type=False,
)
intent_status_enum = postgresql.ENUM(
    "received",
    "applied_directly",
    "proposal_created",
    "rejected",
    "failed",
    name="intent_status_enum",
    create_type=False,
)
proposal_status_enum = postgresql.ENUM(
    "pending",
    "approved",
    "applied",
    "rejected",
    "expired",
    "conflicted",
    name="proposal_status_enum",
    create_type=False,
)
event_category_enum = postgresql.ENUM(
    "user", "context", "command", name="event_category_enum", create_type=False
)
aggregate_period_enum = postgresql.ENUM(
    "daily", "weekly", name="aggregate_period_enum", create_type=False
)
llm_call_status_enum = postgresql.ENUM(
    "success", "fallback", "quota_exceeded", "error", name="llm_call_status_enum", create_type=False
)

ALL_ENUMS = [
    user_role_enum,
    subscription_tier_enum,
    device_status_enum,
    notification_policy_enum,
    task_status_enum,
    task_priority_enum,
    change_source_enum,
    intent_type_enum,
    intent_status_enum,
    proposal_status_enum,
    event_category_enum,
    aggregate_period_enum,
    llm_call_status_enum,
]


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in ALL_ENUMS:
        enum_type.create(bind, checkfirst=True)

    # 1. users
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("google_sub", sa.String(length=255), nullable=True),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("role", user_role_enum, server_default="user", nullable=False),
        sa.Column(
            "subscription_tier", subscription_tier_enum, server_default="free", nullable=False
        ),
        sa.Column("locale", sa.String(length=10), server_default="uk", nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="Europe/Kyiv", nullable=False),
        sa.Column("transcript_retention_days", sa.SmallInteger(), server_default="30", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.UniqueConstraint("google_sub", name="uq_users_google_sub"),
        sa.CheckConstraint(
            "password_hash IS NOT NULL OR google_sub IS NOT NULL",
            name="ck_users_auth_method_present",
        ),
        sa.CheckConstraint(
            "transcript_retention_days IN (0, 7, 30)",
            name="ck_users_transcript_retention_allowed",
        ),
        sa.CheckConstraint("locale IN ('uk', 'en')", name="ck_users_locale_supported"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    # 2. refresh_tokens
    op.create_table(
        "refresh_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_refresh_tokens"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_refresh_tokens_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("token_hash", name="uq_refresh_tokens_token_hash"),
    )
    op.create_index("ix_refresh_tokens_user_revoked", "refresh_tokens", ["user_id", "revoked_at"])
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])

    # 3. device_pairing_codes
    op.create_table(
        "device_pairing_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "device_name", sa.String(length=100), server_default="Contexta Desk", nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_device_pairing_codes"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_device_pairing_codes_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("code_hash", name="uq_device_pairing_codes_code_hash"),
    )
    op.create_index(
        "ix_device_pairing_codes_user_expires", "device_pairing_codes", ["user_id", "expires_at"]
    )

    # 4. desk_devices
    op.create_table(
        "desk_devices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("hardware_uid", sa.String(length=64), nullable=False),
        sa.Column("firmware_version", sa.String(length=32), server_default="1.0.0", nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "token_scope", sa.String(length=64), server_default="context:write", nullable=False
        ),
        sa.Column("status", device_status_enum, server_default="active", nullable=False),
        sa.Column("light_threshold_lux", sa.Float(), server_default="30.0", nullable=False),
        sa.Column(
            "inactivity_timeout_minutes", sa.SmallInteger(), server_default="10", nullable=False
        ),
        sa.Column("last_seq_num", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("is_user_present", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("last_lux", sa.Float(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_desk_devices"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_desk_devices_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("hardware_uid", name="uq_desk_devices_hardware_uid"),
        sa.UniqueConstraint("token_hash", name="uq_desk_devices_token_hash"),
        sa.CheckConstraint(
            "token_scope = 'context:write'", name="ck_desk_devices_device_scope_context_write_only"
        ),
        sa.CheckConstraint(
            "light_threshold_lux >= 0", name="ck_desk_devices_light_threshold_non_negative"
        ),
        sa.CheckConstraint(
            "inactivity_timeout_minutes BETWEEN 1 AND 240",
            name="ck_desk_devices_inactivity_timeout_range",
        ),
        sa.CheckConstraint("last_seq_num >= 0", name="ck_desk_devices_last_seq_num_non_negative"),
    )
    op.create_index("ix_desk_devices_user_status", "desk_devices", ["user_id", "status"])

    # 5. context_profiles
    op.create_table(
        "context_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("color_hex", sa.String(length=7), server_default="#3B82F6", nullable=False),
        sa.Column("physical_button_number", sa.SmallInteger(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "notification_policy",
            notification_policy_enum,
            server_default="normal",
            nullable=False,
        ),
        sa.Column("quiet_hours_start", sa.Time(), nullable=True),
        sa.Column("quiet_hours_end", sa.Time(), nullable=True),
        sa.Column("working_hours_start", sa.Time(), nullable=True),
        sa.Column("working_hours_end", sa.Time(), nullable=True),
        sa.Column(
            "filter_rules",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "ambient_behavior",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_context_profiles"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_context_profiles_user_id_users", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("user_id", "name", name="uq_context_profiles_user_name"),
        sa.CheckConstraint(
            "physical_button_number IS NULL OR physical_button_number BETWEEN 1 AND 4",
            name="ck_context_profiles_physical_button_range",
        ),
        sa.CheckConstraint(
            "color_hex ~ '^#[0-9A-Fa-f]{6}$'",
            name="ck_context_profiles_color_hex_format",
        ),
    )
    op.create_index(
        "uq_context_profiles_one_active_per_user",
        "context_profiles",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_active = TRUE"),
    )
    op.create_index(
        "uq_context_profiles_button_per_user",
        "context_profiles",
        ["user_id", "physical_button_number"],
        unique=True,
        postgresql_where=sa.text("physical_button_number IS NOT NULL"),
    )

    # 6. profile_activity_intervals
    op.create_table(
        "profile_activity_intervals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source", change_source_enum, server_default="web", nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_profile_activity_intervals"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_profile_activity_intervals_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["context_profiles.id"],
            name="fk_profile_activity_intervals_profile_id_context_profiles",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "deactivated_at IS NULL OR deactivated_at >= activated_at",
            name="ck_profile_activity_intervals_deactivated_after_activated",
        ),
    )
    op.create_index(
        "uq_profile_intervals_one_open_per_user",
        "profile_activity_intervals",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("deactivated_at IS NULL"),
    )
    op.create_index(
        "ix_profile_activity_intervals_user_activated",
        "profile_activity_intervals",
        ["user_id", "activated_at"],
    )

    # 7. tasks
    op.create_table(
        "tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", task_status_enum, server_default="todo", nullable=False),
        sa.Column("priority", task_priority_enum, server_default="medium", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lead_time_minutes", sa.Integer(), server_default="30", nullable=False),
        sa.Column("reminder_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recurrence_rule", sa.String(length=255), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tasks"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_tasks_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["context_profiles.id"],
            name="fk_tasks_profile_id_context_profiles",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_tasks_title_not_blank"),
        sa.CheckConstraint(
            "lead_time_minutes BETWEEN 0 AND 43200", name="ck_tasks_lead_time_range"
        ),
        sa.CheckConstraint("version >= 1", name="ck_tasks_version_positive"),
    )
    op.create_index(
        "ix_tasks_user_profile_status_active",
        "tasks",
        ["user_id", "profile_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_tasks_user_due_at_active",
        "tasks",
        ["user_id", "due_at"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # 8. subtasks
    op.create_table(
        "subtasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("is_completed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_subtasks"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["tasks.id"], name="fk_subtasks_task_id_tasks", ondelete="CASCADE"
        ),
        sa.CheckConstraint("length(trim(title)) > 0", name="ck_subtasks_subtask_title_not_blank"),
        sa.CheckConstraint("position >= 0", name="ck_subtasks_subtask_position_non_negative"),
    )
    op.create_index("ix_subtasks_task_position", "subtasks", ["task_id", "position"])

    # 9. intents
    op.create_table(
        "intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("intent_type", intent_type_enum, nullable=False),
        sa.Column("source", change_source_enum, nullable=False),
        sa.Column("raw_input", sa.Text(), nullable=True),
        sa.Column(
            "structured_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("target_task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requires_approval", sa.Boolean(), nullable=False),
        sa.Column(
            "execution_status", intent_status_enum, server_default="received", nullable=False
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_intents"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_intents_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["target_task_id"],
            ["tasks.id"],
            name="fk_intents_target_task_id_tasks",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_profile_id"],
            ["context_profiles.id"],
            name="fk_intents_target_profile_id_context_profiles",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_intents_user_created_at", "intents", ["user_id", "created_at"])

    # 10. change_proposals
    op.create_table(
        "change_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("intent_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_task_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_task_version", sa.Integer(), nullable=True),
        sa.Column("source", change_source_enum, nullable=False),
        sa.Column("intent_type", intent_type_enum, nullable=False),
        sa.Column("original_request_text", sa.Text(), nullable=True),
        sa.Column("previous_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("proposed_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("applied_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "field_confidences",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "uncertain_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", proposal_status_enum, server_default="pending", nullable=False),
        sa.Column("decided_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("supersedes_proposal_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_change_proposals"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_change_proposals_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["intent_id"],
            ["intents.id"],
            name="fk_change_proposals_intent_id_intents",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["target_task_id"],
            ["tasks.id"],
            name="fk_change_proposals_target_task_id_tasks",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_user_id"],
            ["users.id"],
            name="fk_change_proposals_decided_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_proposal_id"],
            ["change_proposals.id"],
            name="fk_change_proposals_supersedes_proposal_id_change_proposals",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "target_task_version IS NULL OR target_task_version >= 1",
            name="ck_change_proposals_proposal_target_version_positive",
        ),
    )
    op.create_index(
        "ix_change_proposals_user_status_expires",
        "change_proposals",
        ["user_id", "status", "expires_at"],
    )
    op.create_index(
        "ix_change_proposals_user_created", "change_proposals", ["user_id", "created_at"]
    )
    op.create_index("ix_change_proposals_target_task", "change_proposals", ["target_task_id"])

    # 11. domain_events
    op.create_table(
        "domain_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("category", event_category_enum, nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("source", change_source_enum, nullable=False),
        sa.Column("sequence_number", sa.BigInteger(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_domain_events"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_domain_events_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["desk_devices.id"],
            name="fk_domain_events_device_id_desk_devices",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_domain_events_user_occurred", "domain_events", ["user_id", "occurred_at"])
    op.create_index(
        "ix_domain_events_user_category_occurred",
        "domain_events",
        ["user_id", "category", "occurred_at"],
    )
    op.create_index(
        "ix_domain_events_unarchived_occurred",
        "domain_events",
        ["occurred_at"],
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    # 12. execution_aggregates
    op.create_table(
        "execution_aggregates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("period_type", aggregate_period_enum, nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("tasks_created", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tasks_completed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tasks_with_deadline", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tasks_completed_on_time", sa.Integer(), server_default="0", nullable=False),
        sa.Column("on_time_rate_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("profile_duration_seconds", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("proposals_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("proposals_approved", sa.Integer(), server_default="0", nullable=False),
        sa.Column("proposals_rejected", sa.Integer(), server_default="0", nullable=False),
        sa.Column("avg_approval_seconds", sa.Float(), nullable=True),
        sa.Column(
            "calculated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_execution_aggregates"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_execution_aggregates_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["context_profiles.id"],
            name="fk_execution_aggregates_profile_id_context_profiles",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "period_end >= period_start", name="ck_execution_aggregates_aggregate_period_bounds"
        ),
        sa.CheckConstraint(
            "tasks_created >= 0", name="ck_execution_aggregates_agg_tasks_created_non_neg"
        ),
        sa.CheckConstraint(
            "tasks_completed >= 0", name="ck_execution_aggregates_agg_tasks_completed_non_neg"
        ),
        sa.CheckConstraint(
            "tasks_with_deadline >= 0",
            name="ck_execution_aggregates_agg_tasks_with_deadline_non_neg",
        ),
        sa.CheckConstraint(
            "tasks_completed_on_time >= 0",
            name="ck_execution_aggregates_agg_tasks_on_time_non_neg",
        ),
        sa.CheckConstraint(
            "on_time_rate_pct IS NULL OR on_time_rate_pct BETWEEN 0 AND 100",
            name="ck_execution_aggregates_agg_on_time_rate_bounds",
        ),
        sa.CheckConstraint(
            "profile_duration_seconds >= 0",
            name="ck_execution_aggregates_agg_profile_duration_non_neg",
        ),
    )
    op.create_index(
        "uq_exec_agg_user_profile_period",
        "execution_aggregates",
        ["user_id", "profile_id", "period_type", "period_start"],
        unique=True,
        postgresql_where=sa.text("profile_id IS NOT NULL"),
    )
    op.create_index(
        "uq_exec_agg_user_total_period",
        "execution_aggregates",
        ["user_id", "period_type", "period_start"],
        unique=True,
        postgresql_where=sa.text("profile_id IS NULL"),
    )

    # 13. llm_usage_logs
    op.create_table(
        "llm_usage_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("intent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider", sa.String(length=32), server_default="gemini", nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("status", llm_call_status_enum, nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "estimated_cost_usd",
            sa.Numeric(precision=10, scale=6),
            server_default="0",
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_llm_usage_logs"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_llm_usage_logs_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["intent_id"],
            ["intents.id"],
            name="fk_llm_usage_logs_intent_id_intents",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("input_tokens >= 0", name="ck_llm_usage_logs_llm_input_tokens_non_neg"),
        sa.CheckConstraint(
            "output_tokens >= 0", name="ck_llm_usage_logs_llm_output_tokens_non_neg"
        ),
        sa.CheckConstraint("latency_ms >= 0", name="ck_llm_usage_logs_llm_latency_non_neg"),
        sa.CheckConstraint("estimated_cost_usd >= 0", name="ck_llm_usage_logs_llm_cost_non_neg"),
    )
    op.create_index("ix_llm_usage_logs_user_created", "llm_usage_logs", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("llm_usage_logs")
    op.drop_table("execution_aggregates")
    op.drop_table("domain_events")
    op.drop_table("change_proposals")
    op.drop_table("intents")
    op.drop_table("subtasks")
    op.drop_table("tasks")
    op.drop_table("profile_activity_intervals")
    op.drop_table("context_profiles")
    op.drop_table("desk_devices")
    op.drop_table("device_pairing_codes")
    op.drop_table("refresh_tokens")
    op.drop_table("users")

    bind = op.get_bind()
    for enum_type in reversed(ALL_ENUMS):
        enum_type.drop(bind, checkfirst=True)
