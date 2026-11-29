# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Models, IDs and errors."""

from datetime import datetime, timedelta, timezone

import pytest
from harness_core import Principal, StageEvent, WorkItem
from harness_core.errors import (
    ConflictError,
    ForbiddenError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)
from harness_core.ids import new_ulid, to_iso
from pydantic import ValidationError as PydanticValidationError

T0 = datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=timezone.utc)


def test_ulids_are_26_chars_and_sort_by_time():
    earlier = new_ulid(1_000)
    later = new_ulid(2_000)
    assert len(earlier) == 26
    assert earlier < later
    assert len({new_ulid() for _ in range(1000)}) == 1000


def test_to_iso_is_fixed_width_utc():
    assert to_iso(T0) == "2026-01-02T03:04:05.678Z"
    other_tz = T0.astimezone(timezone(timedelta(hours=5)))
    assert to_iso(other_tz) == "2026-01-02T03:04:05.678Z"
    assert to_iso(T0.replace(microsecond=0)) == "2026-01-02T03:04:05.000Z"


def test_work_item_api_shape_is_camel_case():
    item = WorkItem(
        item_id="i",
        project_id="p",
        type="feature",
        title="t",
        stage="ideation",
        blocked_on="legal",
        created_by=Principal(type="human", id="u"),
        created_at=T0,
        last_activity_at=T0,
        version=1,
    )
    body = item.to_api()
    assert body["itemId"] == "i"
    assert body["blockedOn"] == "legal"
    assert body["lastActivityAt"] == "2026-01-02T03:04:05.678Z"
    assert body["stage"] == "ideation"
    assert WorkItem(**body) == item


def test_stage_event_uses_from_and_to():
    event = StageEvent(
        event_id="e",
        item_id="i",
        project_id="p",
        from_stage="ideation",
        to_stage="requirements",
        actor=Principal(type="human", id="u"),
        item_version=2,
        at=T0,
    )
    body = event.to_api()
    assert body["from"] == "ideation"
    assert body["to"] == "requirements"
    assert StageEvent(**body) == event


def test_naive_datetimes_are_rejected():
    with pytest.raises(PydanticValidationError):
        WorkItem(
            item_id="i",
            project_id="p",
            type="bug",
            title="t",
            stage="ideation",
            created_by=Principal(type="human", id="u"),
            created_at=T0.replace(tzinfo=None),
            last_activity_at=T0,
            version=1,
        )


@pytest.mark.parametrize(
    ("error", "code", "status"),
    [
        (ValidationError, "VALIDATION", 400),
        (NotFoundError, "NOT_FOUND", 404),
        (ForbiddenError, "FORBIDDEN", 403),
        (ConflictError, "CONFLICT", 409),
        (InvalidTransitionError, "INVALID_TRANSITION", 400),
    ],
)
def test_error_codes(error, code, status):
    exc = error("boom")
    assert exc.status == status
    assert exc.to_api() == {"error": {"code": code, "message": "boom"}}
