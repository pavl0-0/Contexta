from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.adapters.event_publisher import EventPublisher
from app.core.exceptions import DomainValidationError
from app.db.models.admin import AdminAuditLog
from app.db.models.enums import AggregatePeriod, ChangeSource, EventCategory
from app.db.uow import AsyncUnitOfWork
from app.services.analytics_service import AnalyticsService

VALID_MAINTENANCE_JOBS = {
    "expire_proposals",
    "scrub_transcripts",
    "archive_events",
    "recalculate_aggregates",
}


@dataclass(frozen=True)
class MaintenanceRunResult:
    executed_jobs: list[str]
    expired_proposals_count: int
    scrubbed_intents_count: int
    scrubbed_proposals_count: int
    archived_events_count: int
    recalculated_users_count: int
    recalculated_aggregates_count: int
    executed_at: datetime


class MaintenanceService:
    """Server-side compliance housekeeping & batch recalculation runner."""

    def __init__(
        self,
        *,
        analytics_service: AnalyticsService,
        event_publisher: EventPublisher,
    ) -> None:
        self._analytics_service = analytics_service
        self._event_publisher = event_publisher

    async def run_maintenance(
        self,
        uow: AsyncUnitOfWork,
        *,
        admin_user_id: uuid.UUID,
        jobs: list[str],
        target_date: date | None = None,
        request_id: str | None = None,
    ) -> MaintenanceRunResult:
        requested = [j.strip() for j in jobs if j and j.strip()]
        if not requested:
            raise DomainValidationError(
                "At least one maintenance job must be specified.",
                error_code="INVALID_MAINTENANCE_JOB",
            )

        if "all" in requested:
            executed_jobs = [
                "expire_proposals",
                "scrub_transcripts",
                "archive_events",
                "recalculate_aggregates",
            ]
        else:
            invalid = [j for j in requested if j not in VALID_MAINTENANCE_JOBS]
            if invalid:
                raise DomainValidationError(
                    f"Unsupported maintenance job(s): {', '.join(invalid)}.",
                    error_code="INVALID_MAINTENANCE_JOB",
                )
            # Preserve caller order without duplicates
            executed_jobs = list(dict.fromkeys(requested))

        now = datetime.now(UTC)
        expired_count = 0
        scrubbed_intents = 0
        scrubbed_proposals = 0
        archived_events = 0
        recalc_users = 0
        recalc_aggs = 0

        if "expire_proposals" in executed_jobs:
            expired_rows = await uow.proposals.expire_overdue_all(now)
            expired_count = len(expired_rows)
            for pid, uid in expired_rows:
                await self._event_publisher.publish(
                    uow,
                    event_id=uuid.uuid4(),
                    user_id=uid,
                    category=EventCategory.COMMAND,
                    event_type="command.proposal_expired",
                    source=ChangeSource.SYNC,
                    occurred_at=now,
                    payload={"proposal_id": str(pid), "reason": "ttl_24h_maintenance"},
                )

        if "scrub_transcripts" in executed_jobs:
            users_retention = await uow.users.list_users_with_retention()
            for uid, retention_days in users_retention:
                cutoff = now if retention_days == 0 else now - timedelta(days=retention_days)
                scrubbed_intents += await uow.intents.scrub_transcripts_before(uid, cutoff)
                scrubbed_proposals += await uow.proposals.scrub_original_text_before(uid, cutoff)

        if "archive_events" in executed_jobs:
            archived_events = await self._analytics_service.archive_expired_events(uow, commit=False)

        if "recalculate_aggregates" in executed_jobs:
            period_start = target_date or now.date()
            active_user_ids = await uow.users.list_all_active_ids()
            for uid in active_user_ids:
                saved = await self._analytics_service.recalculate_period(
                    uow,
                    user_id=uid,
                    period_type=AggregatePeriod.DAILY,
                    period_start=period_start,
                    reference_now=now,
                    commit=False,
                )
                recalc_users += 1
                recalc_aggs += len(saved)

        summary_payload = {
            "executed_jobs": executed_jobs,
            "target_date": (target_date or now.date()).isoformat(),
            "expired_proposals_count": expired_count,
            "scrubbed_intents_count": scrubbed_intents,
            "scrubbed_proposals_count": scrubbed_proposals,
            "archived_events_count": archived_events,
            "recalculated_users_count": recalc_users,
            "recalculated_aggregates_count": recalc_aggs,
        }
        await uow.admin.create_audit_log(
            AdminAuditLog(
                admin_user_id=admin_user_id,
                action="maintenance.run",
                target_type="maintenance",
                target_id="system",
                new_value=summary_payload,
                request_id=request_id,
            )
        )
        await uow.commit()

        return MaintenanceRunResult(
            executed_jobs=executed_jobs,
            expired_proposals_count=expired_count,
            scrubbed_intents_count=scrubbed_intents,
            scrubbed_proposals_count=scrubbed_proposals,
            archived_events_count=archived_events,
            recalculated_users_count=recalc_users,
            recalculated_aggregates_count=recalc_aggs,
            executed_at=now,
        )
