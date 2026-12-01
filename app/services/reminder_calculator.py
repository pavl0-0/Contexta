from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

from app.db.models.enums import NotificationPolicy, TaskPriority


def is_in_quiet_hours(
    *,
    reference_utc: datetime,
    quiet_hours_start: time | None,
    quiet_hours_end: time | None,
    user_timezone: str,
) -> bool:
    """Check whether a UTC instant falls within the profile's configured quiet window."""
    if quiet_hours_start is None or quiet_hours_end is None or quiet_hours_start == quiet_hours_end:
        return False

    ref_utc = (
        reference_utc.astimezone(UTC)
        if reference_utc.tzinfo
        else reference_utc.replace(tzinfo=UTC)
    )
    local_t = ref_utc.astimezone(ZoneInfo(user_timezone)).time().replace(tzinfo=None)
    if quiet_hours_start < quiet_hours_end:
        return quiet_hours_start <= local_t < quiet_hours_end
    return local_t >= quiet_hours_start or local_t < quiet_hours_end


def calculate_reminder_at(
    *,
    due_at: datetime | None,
    lead_time_minutes: int,
    priority: TaskPriority,
    quiet_hours_start: time | None,
    quiet_hours_end: time | None,
    user_timezone: str,
    notification_policy: NotificationPolicy = NotificationPolicy.NORMAL,
) -> datetime | None:
    """Calculate local reminder timestamp in UTC according to BR-COMP-01 and NotificationPolicy.

    Formula:
        Reminder_Time = Due_DateTime - Lead_Time.
        If policy is SILENT -> None; if policy is URGENT_ONLY and priority != URGENT -> None.
        If Reminder_Time falls into quiet hours of the profile AND priority != URGENT,
        shift Reminder_Time to End_Of_Quiet_Hours in the user's timezone.
    """
    if due_at is None:
        return None
    if notification_policy == NotificationPolicy.SILENT:
        return None
    if notification_policy == NotificationPolicy.URGENT_ONLY and priority != TaskPriority.URGENT:
        return None

    due_utc = due_at.astimezone(UTC) if due_at.tzinfo else due_at.replace(tzinfo=UTC)
    reminder_utc = due_utc - timedelta(minutes=lead_time_minutes)

    if (
        priority == TaskPriority.URGENT
        or quiet_hours_start is None
        or quiet_hours_end is None
        or quiet_hours_start == quiet_hours_end
    ):
        return reminder_utc

    tz = ZoneInfo(user_timezone)
    local_dt = reminder_utc.astimezone(tz)
    local_t = local_dt.time().replace(tzinfo=None)

    if quiet_hours_start < quiet_hours_end:
        # Same-day quiet window, e.g. 01:00 -> 08:00
        if quiet_hours_start <= local_t < quiet_hours_end:
            shifted_local = local_dt.replace(
                hour=quiet_hours_end.hour,
                minute=quiet_hours_end.minute,
                second=quiet_hours_end.second,
                microsecond=0,
            )
            return shifted_local.astimezone(UTC)
    else:
        # Overnight quiet window, e.g. 22:00 -> 08:00
        if local_t >= quiet_hours_start:
            next_day = local_dt.date() + timedelta(days=1)
            shifted_local = datetime.combine(next_day, quiet_hours_end, tzinfo=tz)
            return shifted_local.astimezone(UTC)
        if local_t < quiet_hours_end:
            shifted_local = datetime.combine(local_dt.date(), quiet_hours_end, tzinfo=tz)
            return shifted_local.astimezone(UTC)

    return reminder_utc


def compute_next_occurrence(
    *,
    due_at: datetime | None,
    recurrence_rule: str | None,
    reference_time_utc: datetime,
) -> datetime | None:
    """Compute the next due timestamp for a recurring task upon completion (Section 3.1)."""
    if not recurrence_rule:
        return None
    anchor = due_at or reference_time_utc
    anchor_utc = anchor.astimezone(UTC) if anchor.tzinfo else anchor.replace(tzinfo=UTC)
    ref_utc = (
        reference_time_utc.astimezone(UTC)
        if reference_time_utc.tzinfo
        else reference_time_utc.replace(tzinfo=UTC)
    )
    rule = rrulestr(recurrence_rule, dtstart=anchor_utc.replace(tzinfo=None))
    after_dt = max(anchor_utc, ref_utc).replace(tzinfo=None)
    next_naive = rule.after(after_dt, inc=False)
    if next_naive is None:
        return None
    return next_naive.replace(tzinfo=UTC)
