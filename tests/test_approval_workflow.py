from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.adapters.llm_gateway import StructuredVoiceOutput
from app.db.models.enums import IntentType, TaskPriority
from app.db.models.proposal import ChangeProposal
from tests.conftest import FakeLlmGateway, register_and_auth


@pytest.mark.asyncio
async def test_brc01_brc04_bri01_voice_draft_never_mutates_tasks_until_approved(
    client: httpx.AsyncClient,
    fake_llm: FakeLlmGateway,
) -> None:
    """100% verification of BR-C-01, BR-C-04, BR-I-01."""
    _, headers = await register_and_auth(client)

    # Create an existing task to ensure BR-C-04 does NOT leak other tasks into LLM payload
    await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"title": "TOP_SECRET_OTHER_TASK_DO_NOT_SEND"},
    )

    # Configure LLM to return low confidence on due_at (0.45 < 0.7 -> BR-I-01 example!)
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.CREATE_TASK,
        title="Зустріч наступного тижня",
        due_at_iso="2026-12-09T10:00:00+00:00",
        priority=TaskPriority.HIGH,
        profile_name=None,
        field_confidences={"title": 0.94, "due_at": 0.45, "priority": 0.85},
    )

    v_resp = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "зустрітися наступного тижня"},
    )
    assert v_resp.status_code == 201
    v_data = v_resp.json()
    proposal_id = v_data["proposal"]["id"]
    assert v_data["proposal"]["status"] == "pending"
    assert v_data["uncertain_fields"] == ["due_at"]

    # BR-C-04 verification: ONLY transcript, current_datetime_utc, timezone, profile_names sent!
    assert len(fake_llm.calls) == 1
    sent_payload = fake_llm.calls[0]
    assert set(sent_payload.keys()) == {
        "transcript",
        "current_datetime_utc",
        "timezone",
        "profile_names",
    }
    assert "TOP_SECRET_OTHER_TASK_DO_NOT_SEND" not in str(sent_payload)

    # BR-C-01 verification: tasks list STILL contains ONLY the original manual task!
    tasks_before = (await client.get("/api/v1/tasks", headers=headers)).json()
    assert tasks_before["total"] == 1

    # BR-I-01 verification: one-tap approval WITHOUT confirming/editing 'due_at' MUST fail (422)!
    blocked = await client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        headers=headers,
        json={},
    )
    assert blocked.status_code == 422
    assert blocked.json()["error_code"] == "UNCERTAIN_FIELDS_UNCONFIRMED"
    assert blocked.json()["unconfirmed_fields"] == ["due_at"]

    # Tasks STILL untouched!
    assert (await client.get("/api/v1/tasks", headers=headers)).json()["total"] == 1

    # Now user corrects 'due_at' via overrides and approves -> task is created atomically!
    approved = await client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        headers=headers,
        json={"overrides": {"due_at": "2026-12-10T11:00:00+00:00"}},
    )
    assert approved.status_code == 200
    assert approved.json()["proposal"]["status"] == "applied"
    assert approved.json()["task"]["title"] == "Зустріч наступного тижня"
    assert approved.json()["task"]["version"] == 1

    # Re-approving an already applied proposal -> 409 Invalid transition
    reapprove = await client.post(
        f"/api/v1/proposals/{proposal_id}/approve", headers=headers, json={}
    )
    assert reapprove.status_code == 409
    assert reapprove.json()["error_code"] == "INVALID_PROPOSAL_TRANSITION"


@pytest.mark.asyncio
async def test_bra01_optimistic_conflict_creates_followup_proposal(
    client: httpx.AsyncClient,
    fake_llm: FakeLlmGateway,
) -> None:
    """MF-9 + BR-A-01: reschedule proposal detects concurrent edit and spawns fresh conflict proposal."""
    _, headers = await register_and_auth(client)

    task = (
        await client.post(
            "/api/v1/tasks",
            headers=headers,
            json={
                "title": "Meeting with Oleh",
                "due_at": "2026-12-02T10:00:00+00:00",
            },
        )
    ).json()
    task_id = task["id"]
    assert task["version"] == 1

    # Voice reschedule intent resolves existing task (v1)
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.RESCHEDULE_TASK,
        target_task_hint="Oleh",
        due_at_iso="2026-12-04T15:00:00+00:00",
        field_confidences={"due_at": 0.95},
    )
    v_resp = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "move the meeting with Oleh to Friday at 15:00"},
    )
    assert v_resp.status_code == 201
    p1 = v_resp.json()["proposal"]
    assert p1["target_task_id"] == task_id
    assert p1["target_task_version"] == 1

    # Meanwhile, user manually edits the task in web client -> version becomes 2!
    edit = await client.patch(
        f"/api/v1/tasks/{task_id}",
        headers=headers,
        json={"due_at": "2026-12-03T12:00:00+00:00"},
    )
    assert edit.status_code == 200
    assert edit.json()["version"] == 2

    # Approving stale proposal (expected v1, actual v2) -> 409 + original marked conflicted + new pending proposal!
    conflict = await client.post(
        f"/api/v1/proposals/{p1['id']}/approve", headers=headers, json={}
    )
    assert conflict.status_code == 409
    assert conflict.json()["error_code"] == "OPTIMISTIC_LOCK_CONFLICT"
    followup_id = conflict.json()["followup_proposal_id"]

    old_p = (await client.get(f"/api/v1/proposals/{p1['id']}", headers=headers)).json()
    assert old_p["status"] == "conflicted"

    new_p = (await client.get(f"/api/v1/proposals/{followup_id}", headers=headers)).json()
    assert new_p["status"] == "pending"
    assert new_p["target_task_version"] == 2
    assert new_p["supersedes_proposal_id"] == p1["id"]

    # Approving the fresh v2 proposal succeeds -> task becomes v3!
    ok = await client.post(f"/api/v1/proposals/{followup_id}/approve", headers=headers, json={})
    assert ok.status_code == 200
    assert ok.json()["proposal"]["status"] == "applied"
    assert ok.json()["task"]["version"] == 3


@pytest.mark.asyncio
async def test_brc03_expiration_brf03_rejection_immutability_and_llm_fallback(
    client: httpx.AsyncClient,
    test_app,
    fake_llm: FakeLlmGateway,
) -> None:
    _, headers = await register_and_auth(client)

    # 1) LLM unavailable -> graceful fallback plain draft (Section 3.1 MF-8)
    fake_llm.raise_error = True
    fb = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "Buy birthday gift for Mom"},
    )
    assert fb.status_code == 201
    assert fb.json()["llm_status"] == "fallback"
    p_expire_id = fb.json()["proposal"]["id"]

    # Force expires_at into the past (> 24 hours) to test BR-C-03
    async with test_app.state.session_factory() as session:
        await session.execute(
            update(ChangeProposal)
            .where(ChangeProposal.id == uuid.UUID(p_expire_id))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()

    exp_approve = await client.post(
        f"/api/v1/proposals/{p_expire_id}/approve",
        headers=headers,
        json={"confirmed_uncertain_fields": ["due_at", "priority", "title"]},
    )
    assert exp_approve.status_code == 410
    assert exp_approve.json()["error_code"] == "PROPOSAL_EXPIRED"

    # 2) Reject a second proposal -> permanently kept in history (BR-F-03)
    fake_llm.raise_error = False
    p2_resp = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "Schedule dentist"},
    )
    p2_id = p2_resp.json()["proposal"]["id"]
    rej = await client.post(
        f"/api/v1/proposals/{p2_id}/reject",
        headers=headers,
        json={"reason": "Wrong date"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert rej.json()["decision_reason"] == "Wrong date"

    # BR-F-03: DELETE endpoint does NOT exist -> 405 Method Not Allowed
    del_attempt = await client.delete(f"/api/v1/proposals/{p2_id}", headers=headers)
    assert del_attempt.status_code == 405

    # Both rejected and expired proposals remain permanently queryable in history
    hist = (await client.get("/api/v1/proposals", headers=headers)).json()
    statuses = {item["id"]: item["status"] for item in hist["items"]}
    assert statuses[p_expire_id] == "expired"
    assert statuses[p2_id] == "rejected"


@pytest.mark.asyncio
async def test_unified_intent_pipeline_and_free_llm_quota(
    client: httpx.AsyncClient,
) -> None:
    _, headers = await register_and_auth(client)

    # Manual owner intent (source=web) -> applied directly
    web_intent = await client.post(
        "/api/v1/intents",
        headers=headers,
        json={
            "intent_type": "create_task",
            "source": "web",
            "payload": {"title": "Manual intent task", "priority": "medium"},
        },
    )
    assert web_intent.status_code == 201
    assert web_intent.json()["intent"]["execution_status"] == "applied_directly"
    assert web_intent.json()["task"] is not None
    assert web_intent.json()["proposal"] is None

    # Device/AI intent -> ALWAYS creates Pending proposal (BR-C-01)
    dev_intent = await client.post(
        "/api/v1/intents",
        headers=headers,
        json={
            "intent_type": "delete_task",
            "source": "device",
            "target_task_id": web_intent.json()["task"]["id"],
            "payload": {"deleted": True},
        },
    )
    assert dev_intent.status_code == 201
    assert dev_intent.json()["intent"]["execution_status"] == "proposal_created"
    assert dev_intent.json()["proposal"]["status"] == "pending"

    # Task is NOT deleted yet!
    still_there = await client.get(
        f"/api/v1/tasks/{web_intent.json()['task']['id']}", headers=headers
    )
    assert still_there.status_code == 200

    # Approve delete_task proposal -> task is soft-deleted & proposal is applied
    del_prop_id = dev_intent.json()["proposal"]["id"]
    del_ok = await client.post(
        f"/api/v1/proposals/{del_prop_id}/approve",
        headers=headers,
        json={"decision_reason": "Confirmed delete"},
    )
    assert del_ok.status_code == 200
    assert del_ok.json()["proposal"]["status"] == "applied"
    assert (
        await client.get(f"/api/v1/tasks/{web_intent.json()['task']['id']}", headers=headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_proposal_complete_update_and_monthly_llm_quota_limit(
    client: httpx.AsyncClient,
    fake_llm: FakeLlmGateway,
    test_app,
) -> None:
    """Cover complete_task & update_task proposal approvals + Free tier 30 LLM calls quota."""
    user_data, headers = await register_and_auth(client)

    await client.post(
        "/api/v1/tasks",
        headers=headers,
        json={"title": "Write API docs", "priority": "medium"},
    )

    # 1) Voice update_task proposal -> approve
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.UPDATE_TASK,
        target_task_hint="API docs",
        title="Write OpenAPI 3.1 docs",
        priority=TaskPriority.HIGH,
        field_confidences={"title": 0.95, "priority": 0.90},
    )
    upd_prop = (
        await client.post(
            "/api/v1/voice/structure",
            headers=headers,
            json={"transcript": "rename API docs task and make it high priority"},
        )
    ).json()["proposal"]
    upd_res = await client.post(
        f"/api/v1/proposals/{upd_prop['id']}/approve", headers=headers, json={}
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["task"]["title"] == "Write OpenAPI 3.1 docs"
    assert upd_res.json()["task"]["version"] == 2

    # 2) Voice complete_task proposal -> approve
    fake_llm.next_output = StructuredVoiceOutput(
        intent_type=IntentType.COMPLETE_TASK,
        target_task_hint="OpenAPI",
        field_confidences={"title": 0.99},
    )
    comp_prop = (
        await client.post(
            "/api/v1/voice/structure",
            headers=headers,
            json={"transcript": "mark OpenAPI docs as done"},
        )
    ).json()["proposal"]
    comp_res = await client.post(
        f"/api/v1/proposals/{comp_prop['id']}/approve", headers=headers, json={}
    )
    assert comp_res.status_code == 200
    assert comp_res.json()["task"]["status"] == "done"
    assert comp_res.json()["task"]["version"] == 3

    # 3) Fill remaining Free tier quota up to 30 and assert 31st call returns 429 LLM_QUOTA_EXCEEDED
    from app.db.models.enums import LlmCallStatus
    from app.db.models.llm_usage import LlmUsageLog

    async with test_app.state.session_factory() as session:
        for _ in range(28):
            session.add(
                LlmUsageLog(
                    user_id=uuid.UUID(user_data["user"]["id"]),
                    provider="gemini",
                    model_name="gemini-4-hydrogen",
                    prompt_version="voice_structurer_v1.0",
                    status=LlmCallStatus.SUCCESS,
                )
            )
        await session.commit()

    quota_err = await client.post(
        "/api/v1/voice/structure",
        headers=headers,
        json={"transcript": "one more draft over free limit"},
    )
    assert quota_err.status_code == 429
    assert quota_err.json()["error_code"] == "LLM_QUOTA_EXCEEDED"

