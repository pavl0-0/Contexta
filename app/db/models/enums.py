from __future__ import annotations

from enum import StrEnum

from sqlalchemy import Enum as SAEnum


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


class SubscriptionTier(StrEnum):
    FREE = "free"
    PRO = "pro"


class DeviceStatus(StrEnum):
    ACTIVE = "active"
    BLOCKED = "blocked"
    REVOKED = "revoked"


class NotificationPolicy(StrEnum):
    SILENT = "silent"
    NORMAL = "normal"
    URGENT_ONLY = "urgent_only"


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class ChangeSource(StrEnum):
    VOICE = "voice"
    DEVICE = "device"
    WEB = "web"
    MOBILE = "mobile"
    SYNC = "sync"


class IntentType(StrEnum):
    CREATE_TASK = "create_task"
    UPDATE_TASK = "update_task"
    RESCHEDULE_TASK = "reschedule_task"
    COMPLETE_TASK = "complete_task"
    DELETE_TASK = "delete_task"
    SWITCH_PROFILE = "switch_profile"


class IntentStatus(StrEnum):
    RECEIVED = "received"
    APPLIED_DIRECTLY = "applied_directly"
    PROPOSAL_CREATED = "proposal_created"
    REJECTED = "rejected"
    FAILED = "failed"


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    APPLIED = "applied"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CONFLICTED = "conflicted"


class EventCategory(StrEnum):
    USER = "user"
    CONTEXT = "context"
    COMMAND = "command"


class AggregatePeriod(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"


class LlmCallStatus(StrEnum):
    SUCCESS = "success"
    FALLBACK = "fallback"
    QUOTA_EXCEEDED = "quota_exceeded"
    ERROR = "error"


def pg_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    """Create a native PostgreSQL ENUM binding enum .value strings."""
    return SAEnum(
        enum_cls,
        name=name,
        values_callable=lambda obj: [member.value for member in obj],
        native_enum=True,
    )
