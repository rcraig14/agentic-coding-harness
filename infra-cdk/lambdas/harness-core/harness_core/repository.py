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


def _decode_cursor(
    cursor: str | None,
    *,
    key_names: frozenset[str],
    belongs_to_query: Callable[[dict[str, str]], bool],
) -> dict[str, dict] | None:
    """Turn a cursor from ``_encode_cursor`` back into an ``ExclusiveStartKey``.

    Cursors come back from clients, so a tampered cursor, or one from another
    query, must be refused here as a VALIDATION error rather than reach
    DynamoDB and fail as a server error.

    Args:
        cursor: The cursor string, or None for the first page.
        key_names: The exact attribute names the query's keys have.
        belongs_to_query: Returns True if a decoded key could have come from
            this query (right partition, right sort key prefix).

    Returns:
        The start key in DynamoDB format, or None for the first page.

    Raises:
        ValidationError: if the cursor isn't one this query produced.
    """
    if not cursor:
        return None
    invalid = ValidationError("Invalid pagination cursor")
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (ValueError, TypeError) as exc:
        raise invalid from exc
    if (
        not isinstance(data, dict)
        or set(data) != key_names
        or not all(isinstance(v, str) for v in data.values())
        or not belongs_to_query(data)
    ):
        raise invalid
    return _to_ddb(data)


def _is_project_listing_key(key: dict[str, str]) -> bool:
    project_id = key[keys.PK].removeprefix(keys.PROJECT_PREFIX)
    return (
        key[keys.PK].startswith(keys.PROJECT_PREFIX)
        and key[keys.SK] == keys.META
        and key[keys.GSI1PK] == keys.PROJECTS_GSI1PK
        and key[keys.GSI1SK].endswith(f"#{project_id}")
    )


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


def _condition_failed(cancellation_reason: Mapping[str, Any]) -> bool:
    return cancellation_reason.get("Code") == "ConditionalCheckFailed"


def _concurrent_write_conflict() -> ConflictError:
    """For a transaction DynamoDB cancelled because another write got there first.

    That's usually ``TransactionConflict``: another transaction touched one of
    the same rows (every child write checks its project's row, so two writes
    to one project can collide). Nothing was written, so retrying is safe.
    """
    return ConflictError("Another change was made at the same time; try again")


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

        Args:
            items: The ``TransactItems`` to write.

        Returns:
            An empty list on success. If DynamoDB cancelled the transaction,
            one reason per item, in order: ``{"Code": "None"}`` for items
            that didn't cause it, ``ConditionalCheckFailed`` for a failed
            condition, ``TransactionConflict`` for a clash with another write.

        Raises:
            ClientError: any other error, or a cancellation without reasons.
        """
        try:
            self.client.transact_write_items(TransactItems=items)
            return []
        except ClientError as exc:
            reasons = exc.response.get("CancellationReasons")
            if not _is_transaction_cancelled(exc) or not reasons:
                raise
            return reasons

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
        start = _decode_cursor(
            cursor,
            key_names=frozenset({keys.PK, keys.SK, keys.GSI1PK, keys.GSI1SK}),
            belongs_to_query=_is_project_listing_key,
        )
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
        """Link a repo to a project.

        The same ``provider`` + ``owner/name`` (ignoring case) can only be
        linked to a project once. That's enforced by a claim row written in
        the same transaction as the repo, so two concurrent requests can't
        both link it.

        Raises:
            ValidationError: bad coordinates.
            NotFoundError: the project doesn't exist.
            ConflictError: the repo is already linked, or a concurrent write
                to the project cancelled this one.
        """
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
        repo_row = {
            **keys.repo_key(project_id, repo.repo_id),
            "entity": "repo",
            **_entity_attrs(repo),
        }
        name_claim_row = {
            **self._repo_name_claim_key(repo),
            "entity": "repo_name_claim",
            "repoId": repo.repo_id,
        }
        reasons = self._transact(
            [
                self._project_exists_check(project_id),
                self._put_new_op(repo_row),
                self._put_new_op(name_claim_row),
            ]
        )
        if reasons:
            project_reason, _, name_claim_reason = reasons
            if _condition_failed(project_reason):
                raise NotFoundError(f"Project '{project_id}' not found")
            if _condition_failed(name_claim_reason):
                raise ConflictError(
                    f"{repo.provider} repo '{repo.full_name}' is already linked"
                )
            raise _concurrent_write_conflict()
        return repo

    def unlink_repo(self, project_id: str, repo_id: str) -> None:
        """Unlink a repo, releasing its name so it can be linked again.

        Raises:
            NotFoundError: the repo isn't linked to this project.
            ConflictError: a concurrent write to the project cancelled this one.
        """
        not_found = NotFoundError(
            f"Repo '{repo_id}' not found in project '{project_id}'"
        )
        raw = self._get(keys.repo_key(project_id, repo_id))
        if raw is None:
            raise not_found
        repo = Repo(**raw)
        reasons = self._transact(
            [
                {
                    "Delete": {
                        "TableName": self.table_name,
                        "Key": _to_ddb(keys.repo_key(project_id, repo_id)),
                        "ConditionExpression": "attribute_exists(PK)",
                    }
                },
                {
                    "Delete": {
                        "TableName": self.table_name,
                        "Key": _to_ddb(self._repo_name_claim_key(repo)),
                    }
                },
            ]
        )
        if reasons:
            repo_reason, _ = reasons
            if _condition_failed(repo_reason):
                raise not_found
            raise _concurrent_write_conflict()

    def create_item(
        self,
        project_id: str,
        *,
        type: str,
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
            project_reason = reasons[0]
            if _condition_failed(project_reason):
                raise NotFoundError(f"Project '{project_id}' not found")
            raise _concurrent_write_conflict()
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
            ConsistentRead=True,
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
            }
        }
        reasons = self._transact([update_op, self._put_event_op(event)])
        if reasons:
            item_reason = reasons[0]
            if (
                _condition_failed(item_reason)
                and self._get(keys.item_key(project_id, item_id)) is None
            ):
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
        """A work item's stage events, newest first, one page at a time.

        Raises:
            NotFoundError: the item doesn't exist in this project. Checked
                first, so an item's history can't be read through the wrong
                project.
            ValidationError: a bad ``limit`` or ``cursor``.
        """
        self.get_item(project_id, item_id)
        item_partition = keys.item_pk(item_id)
        kwargs: dict[str, Any] = {
            "TableName": self.table_name,
            "KeyConditionExpression": "PK = :pk AND begins_with(SK, :prefix)",
            "ExpressionAttributeValues": _to_ddb(
                {":pk": item_partition, ":prefix": keys.EVENT_PREFIX}
            ),
            "ScanIndexForward": False,
            "Limit": _page_size(limit),
        }
        start = _decode_cursor(
            cursor,
            key_names=frozenset({keys.PK, keys.SK}),
            belongs_to_query=lambda key: (
                key[keys.PK] == item_partition
                and key[keys.SK].startswith(keys.EVENT_PREFIX)
            ),
        )
        if start:
            kwargs["ExclusiveStartKey"] = start
        response = self.client.query(**kwargs)
        events = [StageEvent(**_from_ddb(i)) for i in response.get("Items", [])]
        return events, _encode_cursor(response.get("LastEvaluatedKey"))

    def _put_new_op(self, row: Mapping[str, Any]) -> dict:
        return {
            "Put": {
                "TableName": self.table_name,
                "Item": _to_ddb(row),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }

    def _put_item_op(self, item: WorkItem) -> dict:
        return self._put_new_op(
            {
                **keys.item_key(item.project_id, item.item_id),
                "entity": "item",
                **_entity_attrs(item),
            }
        )

    def _put_event_op(self, event: StageEvent) -> dict:
        return self._put_new_op(
            {
                **keys.event_key(event.item_id, event.item_version),
                "entity": "stage_event",
                **_entity_attrs(event),
            }
        )

    @staticmethod
    def _repo_name_claim_key(repo: Repo) -> dict[str, str]:
        return keys.repo_name_claim_key(
            repo.project_id, repo.provider, repo.owner, repo.name
        )

    @staticmethod
    def _version_conflict(current: WorkItem, expected_version: int) -> ConflictError:
        return ConflictError(
            f"Work item '{current.item_id}' is at version {current.version}, "
            f"not {expected_version}; reload and try again"
        )
