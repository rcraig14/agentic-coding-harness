# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Domain models for the harness.

Fields are snake_case in Python and camelCase on the wire and in DynamoDB
(the same convention as the feedback Lambda). Datetimes are always UTC and are
serialised as fixed-width ISO 8601 strings with millisecond precision.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    model_validator,
)
from pydantic.alias_generators import to_camel

from .ids import to_iso
from .stages import Stage

MAX_NAME_LENGTH = 200
MAX_TITLE_LENGTH = 300
MAX_DESCRIPTION_LENGTH = 10_000
MAX_REASON_LENGTH = 2_000
MAX_BLOCKED_ON_LENGTH = 500

# Repo coordinates. GitLab owners may be nested groups ("group/subgroup").
REPO_NAME_PATTERN = r"^[A-Za-z0-9_.-]+$"
REPO_OWNER_PATTERN = r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$"
BRANCH_PATTERN = r"^[A-Za-z0-9._/-]+$"

ProviderName = Literal["github", "gitlab"]
WorkItemType = Literal["feature", "bug"]
PrincipalType = Literal["human", "agent"]

PROVIDER_HOSTS: dict[str, str] = {
    "github": "https://github.com",
    "gitlab": "https://gitlab.com",
}


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetimes must be timezone-aware (UTC)")
    return value


UtcDatetime = Annotated[
    datetime,
    AfterValidator(_require_utc),
    PlainSerializer(to_iso, return_type=str, when_used="json"),
]


def _strip(value: str) -> str:
    return value.strip()


Text = Annotated[str, AfterValidator(_strip)]


class HarnessModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
        str_strip_whitespace=True,
    )

    def to_api(self) -> dict:
        """JSON-safe dict with camelCase keys, as returned by the API."""
        return self.model_dump(mode="json", by_alias=True)


class Principal(HarnessModel):
    """Someone who acts on, or owns, a work item: a person or an agent."""

    type: PrincipalType
    id: str = Field(..., min_length=1, max_length=256)


class Project(HarnessModel):
    project_id: str
    name: Text = Field(..., min_length=1, max_length=MAX_NAME_LENGTH)
    description: str = Field("", max_length=MAX_DESCRIPTION_LENGTH)
    created_by: Principal
    created_at: UtcDatetime
    updated_at: UtcDatetime


class Repo(HarnessModel):
    """Coordinates of a repository linked to a project. No credentials."""

    repo_id: str
    project_id: str
    provider: ProviderName
    owner: str = Field(..., min_length=1, max_length=200, pattern=REPO_OWNER_PATTERN)
    name: str = Field(..., min_length=1, max_length=100, pattern=REPO_NAME_PATTERN)
    default_branch: str = Field(
        "main", min_length=1, max_length=255, pattern=BRANCH_PATTERN
    )
    url: str = ""
    created_by: Principal
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _default_url(self) -> "Repo":
        if not self.url:
            self.url = f"{PROVIDER_HOSTS[self.provider]}/{self.owner}/{self.name}"
        return self

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


class WorkItem(HarnessModel):
    item_id: str
    project_id: str
    type: WorkItemType
    title: Text = Field(..., min_length=1, max_length=MAX_TITLE_LENGTH)
    description: str = Field("", max_length=MAX_DESCRIPTION_LENGTH)
    stage: Stage
    owner: Principal | None = None
    blocked_on: str | None = Field(None, max_length=MAX_BLOCKED_ON_LENGTH)
    created_by: Principal
    created_at: UtcDatetime
    last_activity_at: UtcDatetime
    version: int = Field(..., ge=1)


class StageEvent(HarnessModel):
    """One entry in a work item's audit trail.

    ``from_stage`` is None for the event written when the item is created.
    ``item_version`` is the item's version after the move.
    """

    event_id: str
    item_id: str
    project_id: str
    from_stage: Stage | None = Field(None, alias="from")
    to_stage: Stage = Field(..., alias="to")
    actor: Principal
    reason: str | None = Field(None, max_length=MAX_REASON_LENGTH)
    item_version: int = Field(..., ge=1)
    at: UtcDatetime
