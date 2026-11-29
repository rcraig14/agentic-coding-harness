# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""DynamoDB repository layer for the harness table.

All reads and writes of harness entities go through ``HarnessRepository``.
The important invariants it enforces:

- A work item's ``stage`` only changes through ``transition``, which asks the
  stage machine first and then writes the item update and the stage event in
  one ``TransactWriteItems``. The update is conditional on the item still
  being in the expected stage at the expected version, so two concurrent moves
  can't both succeed.
- Every write to a work item bumps its ``version`` and ``lastActivityAt``.
- Children (repos, items) are only written while their project exists.
"""

import base64
import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any, TypeVar

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from . import keys
from .errors import (
    ConflictError,
    GateRequiredError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)
from .ids import new_ulid, to_iso, utc_now
from .models import (
    MAX_REASON_LENGTH,
    Principal,
    Project,
    Repo,
    StageEvent,
    WorkItem,
)
from .stages import (
    INITIAL_STAGE,
    Gate,
    Stage,
    TransitionOutcome,
    evaluate_transition,
)

M = TypeVar("M", bound=BaseModel)

# Fields of a work item that PATCH may change. ``stage`` is deliberately absent.
EDITABLE_ITEM_FIELDS = frozenset({"title", "description", "owner", "blocked_on"})
EDITABLE_PROJECT_FIELDS = frozenset({"name", "description"})

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100

_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


def _build(model: type[M], **data: Any) -> M:
    """Construct a model, turning pydantic errors into our ValidationError."""
    try:
        return model(**data)
    except PydanticValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'body'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ValidationError(details) from exc


def _to_ddb(values: Mapping[str, Any]) -> dict[str, dict]:
    return {k: _serializer.serialize(v) for k, v in values.items() if v is not None}


def _from_ddb(item: Mapping[str, dict]) -> dict[str, Any]:
    return {k: _deserializer.deserialize(v) for k, v in item.items()}


def _entity_attrs(model: BaseModel) -> dict[str, Any]:
    """The model as stored: camelCase, JSON-safe, Nones dropped."""
    return {
        k: v
        for k, v in model.model_dump(mode="json", by_alias=True).items()
        if v is not None
    }


def _encode_cursor(last_key: Mapping[str, dict] | None) -> str | None:
    if not last_key:
        return None
    raw = json.dumps(_from_ddb(last_key), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str | None) -> dict[str, dict] | None:
    if not cursor:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        if not isinstance(data, dict) or not all(
            isinstance(v, str) for v in data.values()
        ):
            raise ValueError("bad cursor shape")
        return _to_ddb(data)
    except (ValueError, TypeError) as exc:
        raise ValidationError("Invalid pagination cursor") from exc


def _page_size(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_PAGE_SIZE
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValidationError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    return limit


def _is_conditional_failure(exc: ClientError) -> bool:
    return exc.response["Error"]["Code"] == "ConditionalCheckFailedException"


def _is_transaction_cancelled(exc: ClientError) -> bool:
    return exc.response["Error"]["Code"] == "TransactionCanceledException"


class HarnessRepository:
    """Typed access to the harness table.

    Args:
        table_name: Name of the harness DynamoDB table.
        client: A boto3 DynamoDB client; one is created if omitted.
        clock: Returns the current UTC datetime; injectable for tests.
    """

    def __init__(
        self,
        table_name: str,
        client: Any | None = None,
        clock: Callable[[], Any] = utc_now,
    ):
        self.table_name = table_name
        self.client = client or boto3.client("dynamodb")
        self._clock = clock

    # ------------------------------------------------------------------ helpers

    def _get(self, key: Mapping[str, str], consistent: bool = True) -> dict | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key=_to_ddb(key),
            ConsistentRead=consistent,
        )
        item = response.get("Item")
        return _from_ddb(item) if item else None

    def _query_all(self, **kwargs: Any) -> list[dict]:
        results: list[dict] = []
        paginator = self.client.get_paginator("query")
        for page in paginator.paginate(TableName=self.table_name, **kwargs):
            results.extend(_from_ddb(i) for i in page.get("Items", []))
        return results

    def _project_exists_check(self, project_id: str) -> dict:
        return {
            "ConditionCheck": {
                "TableName": self.table_name,
                "Key": _to_ddb(keys.project_key(project_id)),
                "ConditionExpression": "attribute_exists(PK)",
            }
        }

    def _transact(self, items: list[dict]) -> list[dict]:
        """Run a transaction, returning the cancellation reasons on failure.

        Returns an empty list on success. On a cancelled transaction, returns
        one reason dict per item (``{"Code": "None"}`` for the ones that
        didn't fail). Other errors are re-raised.
        """
        try:
            self.client.transact_write_items(TransactItems=items)
            return []
        except ClientError as exc:
            if not _is_transaction_cancelled(exc):
                raise
            reasons = exc.response.get("CancellationReasons")
            if not reasons:
                # Some SDKs/emulators only put the reasons in the message.
                reasons = [{"Code": "Unknown"} for _ in items]
            return reasons

    # ----------------------------------------------------------------- projects

    def create_project(
        self, *, name: str, actor: Principal, description: str = ""
    ) -> Project:
        now = self._clock()
        project = _build(
            Project,
            project_id=new_ulid(),
            name=name,
            description=description or "",
            created_by=actor,
            created_at=now,
            updated_at=now,
        )
        attrs = {
            **keys.project_key(project.project_id),
            **keys.project_gsi1(project.name, project.project_id),
            "entity": "project",
            **_entity_attrs(project),
        }
        self.client.put_item(
            TableName=self.table_name,
            Item=_to_ddb(attrs),
            ConditionExpression="attribute_not_exists(PK)",
        )
        return project

    def get_project(self, project_id: str) -> Project:
        raw = self._get(keys.project_key(project_id))
        if raw is None:
            raise NotFoundError(f"Project '{project_id}' not found")
        return Project(**raw)

    def list_projects(
        self, *, limit: int | None = None, cursor: str | None = None
    ) -> tuple[list[Project], str | None]:
        """Projects sorted by name (case-insensitive), one page at a time."""
        kwargs: dict[str, Any] = {
            "TableName": self.table_name,
            "IndexName": keys.GSI1,
            "KeyConditionExpression": "GSI1PK = :pk",
            "ExpressionAttributeValues": _to_ddb({":pk": keys.PROJECTS_GSI1PK}),
            "Limit": _page_size(limit),
        }
        start = _decode_cursor(cursor)
        if start:
            kwargs["ExclusiveStartKey"] = start
        response = self.client.query(**kwargs)
        projects = [Project(**_from_ddb(i)) for i in response.get("Items", [])]
        return projects, _encode_cursor(response.get("LastEvaluatedKey"))

    def update_project(self, project_id: str, changes: Mapping[str, Any]) -> Project:
        """Update a project's name and/or description.

        Args:
            changes: snake_case field names to new values. Only ``name`` and
                ``description`` are accepted.
        """
        unknown = set(changes) - EDITABLE_PROJECT_FIELDS
        if unknown:
            raise ValidationError(
                f"Cannot update project field(s): {', '.join(sorted(unknown))}"
            )
        current = self.get_project(project_id)
        if not changes:
            return current

        updated = _build(
            Project,
            **{
                **current.model_dump(),
                **changes,
                "description": changes.get("description", current.description) or "",
                "updated_at": self._clock(),
            },
        )
        values: dict[str, Any] = {
            ":name": updated.name,
            ":description": updated.description,
            ":updatedAt": to_iso(updated.updated_at),
            ":gsi1sk": keys.project_gsi1(updated.name, project_id)[keys.GSI1SK],
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=_to_ddb(keys.project_key(project_id)),
                UpdateExpression=(
                    "SET #name = :name, #description = :description, "
                    "#updatedAt = :updatedAt, GSI1SK = :gsi1sk"
                ),
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={
                    "#name": "name",
                    "#description": "description",
                    "#updatedAt": "updatedAt",
                },
                ExpressionAttributeValues=_to_ddb(values),
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                raise NotFoundError(f"Project '{project_id}' not found") from exc
            raise
        return updated

    # -------------------------------------------------------------------- repos

    def list_repos(self, project_id: str) -> list[Repo]:
        rows = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=_to_ddb(
                {":pk": keys.project_pk(project_id), ":prefix": keys.REPO_PREFIX}
            ),
            ConsistentRead=True,
        )
        return [Repo(**r) for r in rows]

    def link_repo(
        self,
        project_id: str,
        *,
        provider: str,
        owner: str,
        name: str,
        actor: Principal,
        default_branch: str | None = None,
    ) -> Repo:
        """Link a repo to a project. Linking the same repo twice is a conflict."""
        self.get_project(project_id)
        repo = _build(
            Repo,
            repo_id=new_ulid(),
            project_id=project_id,
            provider=provider,
            owner=owner,
            name=name,
            created_by=actor,
            created_at=self._clock(),
            **({"default_branch": default_branch} if default_branch else {}),
        )
        for existing in self.list_repos(project_id):
            if (
                existing.provider == repo.provider
                and existing.full_name.lower() == repo.full_name.lower()
            ):
                raise ConflictError(
                    f"{repo.provider} repo '{repo.full_name}' is already linked"
                )

        attrs = {
            **keys.repo_key(project_id, repo.repo_id),
            "entity": "repo",
            **_entity_attrs(repo),
        }
        reasons = self._transact(
            [
                self._project_exists_check(project_id),
                {
                    "Put": {
                        "TableName": self.table_name,
                        "Item": _to_ddb(attrs),
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
            ]
        )
        if reasons:
            raise NotFoundError(f"Project '{project_id}' not found")
        return repo

    def unlink_repo(self, project_id: str, repo_id: str) -> None:
        try:
            self.client.delete_item(
                TableName=self.table_name,
                Key=_to_ddb(keys.repo_key(project_id, repo_id)),
                ConditionExpression="attribute_exists(PK)",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                raise NotFoundError(
                    f"Repo '{repo_id}' not found in project '{project_id}'"
                ) from exc
            raise

    # --------------------------------------------------------------- work items

    def create_item(
        self,
        project_id: str,
        *,
        type: str,  # noqa: A002 - mirrors the API field name
        title: str,
        actor: Principal,
        description: str = "",
    ) -> tuple[WorkItem, StageEvent]:
        """Create a work item in the initial stage.

        Also writes a "created" stage event (``from`` is None), in the same
        transaction, so the history starts with who created the item.
        """
        now = self._clock()
        item = _build(
            WorkItem,
            item_id=new_ulid(),
            project_id=project_id,
            type=type,
            title=title,
            description=description or "",
            stage=INITIAL_STAGE,
            created_by=actor,
            created_at=now,
            last_activity_at=now,
            version=1,
        )
        event = StageEvent(
            event_id=new_ulid(),
            item_id=item.item_id,
            project_id=project_id,
            from_stage=None,
            to_stage=INITIAL_STAGE,
            actor=actor,
            reason="Created",
            item_version=1,
            at=now,
        )
        reasons = self._transact(
            [
                self._project_exists_check(project_id),
                self._put_item_op(item),
                self._put_event_op(event),
            ]
        )
        if reasons:
            raise NotFoundError(f"Project '{project_id}' not found")
        return item, event

    def get_item(self, project_id: str, item_id: str) -> WorkItem:
        raw = self._get(keys.item_key(project_id, item_id))
        if raw is None:
            raise NotFoundError(
                f"Work item '{item_id}' not found in project '{project_id}'"
            )
        return WorkItem(**raw)

    def list_items(self, project_id: str) -> list[WorkItem]:
        """Every work item in a project (board data), oldest first."""
        rows = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=_to_ddb(
                {":pk": keys.project_pk(project_id), ":prefix": keys.ITEM_PREFIX}
            ),
        )
        return [WorkItem(**r) for r in rows]

    def update_item(
        self,
        project_id: str,
        item_id: str,
        *,
        expected_version: int,
        changes: Mapping[str, Any],
    ) -> WorkItem:
        """Update a work item's editable fields, checking the version.

        Args:
            changes: snake_case field names to new values. ``owner`` and
                ``blocked_on`` may be None to clear them. ``stage`` is refused:
                use ``transition``.

        Raises:
            ValidationError: an unknown or non-editable field, or a bad value.
            NotFoundError: the item doesn't exist.
            ConflictError: the item's version isn't ``expected_version``.
        """
        if "stage" in changes:
            raise ValidationError(
                "stage cannot be changed by an update; use a transition"
            )
        unknown = set(changes) - EDITABLE_ITEM_FIELDS
        if unknown:
            raise ValidationError(
                f"Cannot update work item field(s): {', '.join(sorted(unknown))}"
            )

        current = self.get_item(project_id, item_id)
        if current.version != expected_version:
            raise self._version_conflict(current, expected_version)
        if not changes:
            return current

        now = self._clock()
        updated = _build(
            WorkItem,
            **{
                **current.model_dump(),
                **changes,
                "description": changes.get("description", current.description) or "",
                "last_activity_at": now,
                "version": current.version + 1,
            },
        )

        stored = _entity_attrs(updated)
        set_parts = ["#version = :newVersion", "#lastActivityAt = :now"]
        remove_parts: list[str] = []
        names: dict[str, str] = {
            "#version": "version",
            "#lastActivityAt": "lastActivityAt",
        }
        values: dict[str, Any] = {
            ":newVersion": updated.version,
            ":now": to_iso(now),
            ":expected": expected_version,
        }
        for field in sorted(changes):
            attr = WorkItem.model_fields[field].alias or field
            names[f"#{attr}"] = attr
            if attr in stored:
                set_parts.append(f"#{attr} = :{attr}")
                values[f":{attr}"] = stored[attr]
            else:
                remove_parts.append(f"#{attr}")

        expression = "SET " + ", ".join(set_parts)
        if remove_parts:
            expression += " REMOVE " + ", ".join(remove_parts)

        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=_to_ddb(keys.item_key(project_id, item_id)),
                UpdateExpression=expression,
                ConditionExpression="attribute_exists(PK) AND #version = :expected",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=_to_ddb(values),
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                raise
            old = exc.response.get("Item")
            if old is None and self._get(keys.item_key(project_id, item_id)) is None:
                raise NotFoundError(
                    f"Work item '{item_id}' not found in project '{project_id}'"
                ) from exc
            raise ConflictError(
                f"Work item '{item_id}' was changed by someone else; "
                "reload and try again"
            ) from exc
        return updated

    def transition(
        self,
        project_id: str,
        item_id: str,
        *,
        to: Stage | str,
        expected_version: int,
        actor: Principal,
        reason: str | None = None,
        satisfied_gates: Iterable[Gate] = (),
    ) -> tuple[WorkItem, StageEvent]:
        """Move a work item to another stage.

        The stage machine decides whether the move is allowed. If it is, the
        item update (conditional on ``stage = from AND version = expected``)
        and the stage event are written in one transaction: both happen, or
        neither does.

        Raises:
            NotFoundError: the item doesn't exist.
            ConflictError: the item's version isn't ``expected_version``, or it
                changed between the read and the write.
            InvalidTransitionError: the stage machine doesn't allow the move.
            GateRequiredError: the move needs a gate that isn't satisfied.
            ValidationError: a backward move without a reason, or a reason
                that's too long.
        """
        current = self.get_item(project_id, item_id)
        if current.version != expected_version:
            raise self._version_conflict(current, expected_version)

        decision = evaluate_transition(
            current.stage, to, satisfied_gates=frozenset(satisfied_gates)
        )
        if decision.outcome is TransitionOutcome.INVALID:
            raise InvalidTransitionError(decision.message)
        if decision.outcome is TransitionOutcome.GATE_REQUIRED:
            assert decision.gate is not None
            raise GateRequiredError(decision.message, decision.gate)

        reason = (reason or "").strip() or None
        if decision.reason_required and not reason:
            raise ValidationError("A reason is required to move an item back")
        if reason and len(reason) > MAX_REASON_LENGTH:
            raise ValidationError(
                f"reason must be at most {MAX_REASON_LENGTH} characters"
            )

        assert decision.to_stage is not None
        now = self._clock()
        new_version = current.version + 1
        updated = current.model_copy(
            update={
                "stage": decision.to_stage,
                "version": new_version,
                "last_activity_at": now,
            }
        )
        event = StageEvent(
            event_id=new_ulid(),
            item_id=item_id,
            project_id=project_id,
            from_stage=current.stage,
            to_stage=decision.to_stage,
            actor=actor,
            reason=reason,
            item_version=new_version,
            at=now,
        )

        update_op = {
            "Update": {
                "TableName": self.table_name,
                "Key": _to_ddb(keys.item_key(project_id, item_id)),
                "UpdateExpression": (
                    "SET #stage = :to, #version = :newVersion, #lastActivityAt = :now"
                ),
                "ConditionExpression": (
                    "attribute_exists(PK) AND #stage = :from AND #version = :expected"
                ),
                "ExpressionAttributeNames": {
                    "#stage": "stage",
                    "#version": "version",
                    "#lastActivityAt": "lastActivityAt",
                },
                "ExpressionAttributeValues": _to_ddb(
                    {
                        ":to": decision.to_stage.value,
                        ":from": current.stage.value,
                        ":expected": expected_version,
                        ":newVersion": new_version,
                        ":now": to_iso(now),
                    }
                ),
                "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
            }
        }
        reasons = self._transact([update_op, self._put_event_op(event)])
        if reasons:
            if self._get(keys.item_key(project_id, item_id)) is None:
                raise NotFoundError(
                    f"Work item '{item_id}' not found in project '{project_id}'"
                )
            raise ConflictError(
                f"Work item '{item_id}' was moved or changed by someone else; "
                "reload and try again"
            )
        return updated, event

    def list_history(
        self,
        project_id: str,
        item_id: str,
        *,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> tuple[list[StageEvent], str | None]:
        """A work item's stage events, newest first, one page at a time."""
        # Confirms the item belongs to this project before exposing its history.
        self.get_item(project_id, item_id)
        kwargs: dict[str, Any] = {
            "TableName": self.table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :prefix)",
            "ExpressionAttributeValues": _to_ddb(
                {":pk": keys.item_pk(item_id), ":prefix": keys.EVENT_PREFIX}
            ),
            "ScanIndexForward": False,
            "Limit": _page_size(limit),
        }
        start = _decode_cursor(cursor)
        if start:
            kwargs["ExclusiveStartKey"] = start
        response = self.client.query(**kwargs)
        events = [StageEvent(**_from_ddb(i)) for i in response.get("Items", [])]
        return events, _encode_cursor(response.get("LastEvaluatedKey"))

    # ----------------------------------------------------------- write helpers

    def _put_item_op(self, item: WorkItem) -> dict:
        attrs = {
            **keys.item_key(item.project_id, item.item_id),
            "entity": "item",
            **_entity_attrs(item),
        }
        return {
            "Put": {
                "TableName": self.table_name,
                "Item": _to_ddb(attrs),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    def _put_event_op(self, event: StageEvent) -> dict:
        attrs = {
            **keys.event_key(event.item_id, to_iso(event.at), event.event_id),
            "entity": "stage_event",
            **_entity_attrs(event),
        }
        return {
            "Put": {
                "TableName": self.table_name,
                "Item": _to_ddb(attrs),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    @staticmethod
    def _version_conflict(current: WorkItem, expected_version: int) -> ConflictError:
        return ConflictError(
            f"Work item '{current.item_id}' is at version {current.version}, "
            f"not {expected_version}; reload and try again"
        )
