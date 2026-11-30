"""HarnessRepository against moto's DynamoDB."""

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
from botocore.exceptions import ClientError
from conftest import TABLE_NAME
from harness_core import (
    ConflictError,
    Gate,
    GateRequiredError,
    HarnessRepository,
    InvalidTransitionError,
    NotFoundError,
    Principal,
    Stage,
    ValidationError,
)


def raw_rows(ddb, pk):
    return ddb.query(
        TableName=TABLE_NAME,
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues={":pk": {"S": pk}},
    )["Items"]


@pytest.fixture
def project(repo, alice):
    return repo.create_project(name="Payments", description="Money", actor=alice)


@pytest.fixture
def item(repo, project, alice):
    created, _ = repo.create_item(
        project.project_id, type="feature", title="Refunds", actor=alice
    )
    return created


# ---------------------------------------------------------------- projects


def test_create_and_get_project(repo, project, alice):
    fetched = repo.get_project(project.project_id)
    assert fetched == project
    assert fetched.created_by == alice
    assert len(project.project_id) == 26


def test_project_keys(ddb, project):
    (row,) = raw_rows(ddb, f"PROJECT#{project.project_id}")
    assert row["SK"] == {"S": "META"}
    assert row["GSI1PK"] == {"S": "PROJECTS"}
    assert row["GSI1SK"] == {"S": f"payments#{project.project_id}"}
    assert row["entity"] == {"S": "project"}


def test_get_unknown_project(repo):
    with pytest.raises(NotFoundError):
        repo.get_project("nope")


def test_create_project_validates(repo, alice):
    with pytest.raises(ValidationError, match="name"):
        repo.create_project(name="   ", actor=alice)
    with pytest.raises(ValidationError):
        repo.create_project(name="x" * 201, actor=alice)


def test_list_projects_sorted_by_name_and_paginated(repo, alice):
    for name in ["zeta", "Alpha", "mike", "Bravo"]:
        repo.create_project(name=name, actor=alice)

    page1, cursor = repo.list_projects(limit=3)
    assert [p.name for p in page1] == ["Alpha", "Bravo", "mike"]
    assert cursor
    page2, cursor2 = repo.list_projects(limit=3, cursor=cursor)
    assert [p.name for p in page2] == ["zeta"]
    assert cursor2 is None


def encode_cursor(key):
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode()


def test_list_projects_rejects_bad_cursor_and_limit(repo):
    with pytest.raises(ValidationError):
        repo.list_projects(cursor="not-a-cursor")
    with pytest.raises(ValidationError):
        repo.list_projects(limit=0)


@pytest.mark.parametrize(
    "key",
    [
        {"PK": "PROJECT#1", "SK": "META"},
        {"PK": "PROJECT#1", "SK": "META", "GSI1PK": "PROJECTS"},
        {"PK": "PROJECT#1", "SK": "META", "GSI1PK": "OTHER", "GSI1SK": "a#1"},
        {"PK": "PROJECT#1", "SK": "ITEM#2", "GSI1PK": "PROJECTS", "GSI1SK": "a#1"},
        {"PK": "ITEM#1", "SK": "META", "GSI1PK": "PROJECTS", "GSI1SK": "a#1"},
        {"PK": "PROJECT#1", "SK": "META", "GSI1PK": "PROJECTS", "GSI1SK": "a#2"},
        {"PK": "PROJECT#1", "SK": "META", "GSI1PK": "PROJECTS", "GSI1SK": 5},
        {"PK": "ITEM#1", "SK": "EVENT#0000000001"},
    ],
)
def test_list_projects_rejects_cursors_it_did_not_issue(repo, project, key):
    with pytest.raises(ValidationError, match="cursor"):
        repo.list_projects(cursor=encode_cursor(key))


def test_update_project(repo, ddb, project):
    updated = repo.update_project(project.project_id, {"name": "Billing"})
    assert updated.name == "Billing"
    assert updated.description == "Money"
    assert repo.get_project(project.project_id) == updated
    (row,) = raw_rows(ddb, f"PROJECT#{project.project_id}")
    assert row["GSI1SK"] == {"S": f"billing#{project.project_id}"}


def test_update_project_rejects_unknown_fields_and_ids(repo, project):
    with pytest.raises(ValidationError):
        repo.update_project(project.project_id, {"createdBy": "x"})
    with pytest.raises(NotFoundError):
        repo.update_project("nope", {"name": "x"})


# ------------------------------------------------------------------- repos


def test_link_list_and_unlink_repos(repo, project, alice):
    api = repo.link_repo(
        project.project_id,
        provider="github",
        owner="org",
        name="payments-api",
        actor=alice,
    )
    web = repo.link_repo(
        project.project_id,
        provider="gitlab",
        owner="org/web",
        name="payments-web",
        default_branch="develop",
        actor=alice,
    )
    assert api.url == "https://github.com/org/payments-api"
    assert api.default_branch == "main"
    assert web.url == "https://gitlab.com/org/web/payments-web"
    assert web.default_branch == "develop"
    assert repo.list_repos(project.project_id) == [api, web]

    repo.unlink_repo(project.project_id, api.repo_id)
    assert repo.list_repos(project.project_id) == [web]
    with pytest.raises(NotFoundError):
        repo.unlink_repo(project.project_id, api.repo_id)


def test_link_same_repo_twice_conflicts(repo, project, alice):
    kwargs = dict(provider="github", owner="org", name="api", actor=alice)
    repo.link_repo(project.project_id, **kwargs)
    with pytest.raises(ConflictError, match="already linked"):
        repo.link_repo(project.project_id, **{**kwargs, "name": "API"})
    assert len(repo.list_repos(project.project_id)) == 1


def test_duplicate_check_is_enforced_by_the_write(repo, ddb, project, alice):
    """The claim row, not a read beforehand, stops a duplicate link.

    The first link's claim row is the only thing the second link can see, so
    if only a read-then-write check guarded this, it would not be refused.
    """
    first = repo.link_repo(
        project.project_id, provider="github", owner="org", name="api", actor=alice
    )
    ddb.delete_item(
        TableName=TABLE_NAME,
        Key={
            "PK": {"S": f"PROJECT#{project.project_id}"},
            "SK": {"S": f"REPO#{first.repo_id}"},
        },
    )
    with pytest.raises(ConflictError, match="already linked"):
        repo.link_repo(
            project.project_id, provider="github", owner="Org", name="api", actor=alice
        )


def test_unlinking_a_repo_frees_its_name(repo, ddb, project, alice):
    kwargs = dict(provider="github", owner="org", name="api", actor=alice)
    first = repo.link_repo(project.project_id, **kwargs)
    repo.unlink_repo(project.project_id, first.repo_id)
    remaining = [r["SK"]["S"] for r in raw_rows(ddb, f"PROJECT#{project.project_id}")]
    assert remaining == ["META"]
    second = repo.link_repo(project.project_id, **kwargs)
    assert repo.list_repos(project.project_id) == [second]


def test_same_repo_name_on_another_provider_is_allowed(repo, project, alice):
    repo.link_repo(
        project.project_id, provider="github", owner="org", name="api", actor=alice
    )
    repo.link_repo(
        project.project_id, provider="gitlab", owner="org", name="api", actor=alice
    )
    assert len(repo.list_repos(project.project_id)) == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("owner", ".."),
        ("owner", "."),
        ("owner", "-org"),
        ("owner", "group//sub"),
        ("owner", "org/"),
        ("name", ".."),
        ("name", "bad name"),
        ("name", "a#b"),
        ("default_branch", "-oops"),
        ("default_branch", "a..b"),
        ("default_branch", "feature/"),
        ("default_branch", "/feature"),
        ("default_branch", "a//b"),
        ("default_branch", "topic.lock"),
        ("default_branch", "feature/x.lock"),
        ("default_branch", ".hidden"),
        ("default_branch", "feature/.hidden"),
        ("default_branch", "ends-with."),
        ("default_branch", "has space"),
        ("default_branch", "at@{1}"),
    ],
)
def test_unsafe_repo_coordinates_are_refused(repo, project, alice, field, value):
    coordinates = {"owner": "org", "name": "api", "default_branch": "main"}
    coordinates[field] = value
    with pytest.raises(ValidationError):
        repo.link_repo(
            project.project_id, provider="github", actor=alice, **coordinates
        )
    assert repo.list_repos(project.project_id) == []


@pytest.mark.parametrize(
    ("owner", "name", "branch"),
    [
        ("org", "payments-api", "main"),
        ("group/sub-group", "web.app", "release/2026.01"),
        ("o_r.g", "-dash-first", "feature/JIRA-12_fix"),
        ("org", ".github", "v1.2.3"),
    ],
)
def test_valid_repo_coordinates_are_accepted(repo, project, alice, owner, name, branch):
    linked = repo.link_repo(
        project.project_id,
        provider="gitlab",
        owner=owner,
        name=name,
        default_branch=branch,
        actor=alice,
    )
    assert linked.url == f"https://gitlab.com/{owner}/{name}"


def test_link_repo_validates(repo, project, alice):
    with pytest.raises(ValidationError):
        repo.link_repo(
            project.project_id, provider="svn", owner="o", name="n", actor=alice
        )
    with pytest.raises(ValidationError):
        repo.link_repo(
            project.project_id,
            provider="github",
            owner="o",
            name="bad name",
            actor=alice,
        )


def test_link_repo_to_unknown_project(repo, ddb, alice):
    with pytest.raises(NotFoundError):
        repo.link_repo("nope", provider="github", owner="o", name="n", actor=alice)
    assert ddb.scan(TableName=TABLE_NAME)["Count"] == 0


def cancel_transactions_with(monkeypatch, repo, codes):
    """Make every transaction fail the way DynamoDB cancels one."""

    def cancelled(**_):
        raise ClientError(
            {
                "Error": {"Code": "TransactionCanceledException", "Message": "x"},
                "CancellationReasons": [{"Code": code} for code in codes],
            },
            "TransactWriteItems",
        )

    monkeypatch.setattr(repo.client, "transact_write_items", cancelled)


def test_concurrent_write_while_linking_a_repo_is_a_conflict(
    repo, project, alice, monkeypatch
):
    cancel_transactions_with(monkeypatch, repo, ["TransactionConflict", "None", "None"])
    with pytest.raises(ConflictError, match="same time"):
        repo.link_repo(
            project.project_id, provider="github", owner="o", name="n", actor=alice
        )


def test_concurrent_write_while_creating_an_item_is_a_conflict(
    repo, project, alice, monkeypatch
):
    cancel_transactions_with(monkeypatch, repo, ["TransactionConflict", "None", "None"])
    with pytest.raises(ConflictError, match="same time"):
        repo.create_item(project.project_id, type="bug", title="x", actor=alice)


def test_concurrent_write_while_unlinking_is_a_conflict(
    repo, project, alice, monkeypatch
):
    linked = repo.link_repo(
        project.project_id, provider="github", owner="o", name="n", actor=alice
    )
    cancel_transactions_with(monkeypatch, repo, ["None", "TransactionConflict"])
    with pytest.raises(ConflictError, match="same time"):
        repo.unlink_repo(project.project_id, linked.repo_id)


def test_concurrent_write_during_a_transition_is_a_conflict(
    repo, project, item, alice, monkeypatch
):
    cancel_transactions_with(monkeypatch, repo, ["TransactionConflict", "None"])
    with pytest.raises(ConflictError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=alice,
        )


# -------------------------------------------------------------- work items


def test_create_item_starts_in_ideation_with_a_created_event(repo, project, alice):
    item, event = repo.create_item(
        project.project_id, type="bug", title="  Broken  ", actor=alice
    )
    assert item.stage is Stage.IDEATION
    assert item.version == 1
    assert item.title == "Broken"
    assert item.last_activity_at == item.created_at
    assert repo.get_item(project.project_id, item.item_id) == item

    history, _ = repo.list_history(project.project_id, item.item_id)
    assert history == [event]
    assert event.from_stage is None
    assert event.to_stage is Stage.IDEATION
    assert event.actor == alice


def test_create_item_in_unknown_project_writes_nothing(repo, ddb, alice):
    with pytest.raises(NotFoundError):
        repo.create_item("nope", type="bug", title="x", actor=alice)
    assert ddb.scan(TableName=TABLE_NAME)["Count"] == 0


def test_create_item_validates(repo, project, alice):
    with pytest.raises(ValidationError):
        repo.create_item(project.project_id, type="epic", title="x", actor=alice)
    with pytest.raises(ValidationError):
        repo.create_item(project.project_id, type="bug", title="", actor=alice)


def test_list_items_returns_only_items(repo, project, alice):
    repo.link_repo(
        project.project_id, provider="github", owner="o", name="n", actor=alice
    )
    a, _ = repo.create_item(project.project_id, type="feature", title="A", actor=alice)
    b, _ = repo.create_item(project.project_id, type="bug", title="B", actor=alice)
    assert {i.item_id for i in repo.list_items(project.project_id)} == {
        a.item_id,
        b.item_id,
    }


def test_get_item_is_scoped_to_its_project(repo, item, alice):
    other = repo.create_project(name="Other", actor=alice)
    with pytest.raises(NotFoundError):
        repo.get_item(other.project_id, item.item_id)
    with pytest.raises(NotFoundError):
        repo.list_history(other.project_id, item.item_id)


def test_update_item_fields(repo, project, item, bob):
    updated = repo.update_item(
        project.project_id,
        item.item_id,
        expected_version=1,
        changes={"title": "Partial refunds", "owner": bob, "blocked_on": "legal"},
    )
    assert updated.version == 2
    assert updated.title == "Partial refunds"
    assert updated.owner == bob
    assert updated.blocked_on == "legal"
    assert updated.stage is Stage.IDEATION
    assert updated.last_activity_at >= item.last_activity_at
    assert repo.get_item(project.project_id, item.item_id) == updated

    cleared = repo.update_item(
        project.project_id,
        item.item_id,
        expected_version=2,
        changes={"owner": None, "blocked_on": None},
    )
    assert cleared.owner is None and cleared.blocked_on is None
    assert repo.get_item(project.project_id, item.item_id) == cleared


def test_update_item_rejects_stage(repo, project, item):
    with pytest.raises(ValidationError, match="transition"):
        repo.update_item(
            project.project_id,
            item.item_id,
            expected_version=1,
            changes={"stage": "requirements"},
        )
    assert repo.get_item(project.project_id, item.item_id).stage is Stage.IDEATION


def test_update_item_rejects_other_fields(repo, project, item):
    for field in ("version", "type", "created_by", "nope"):
        with pytest.raises(ValidationError):
            repo.update_item(
                project.project_id,
                item.item_id,
                expected_version=1,
                changes={field: "x"},
            )


def test_update_item_stale_version_conflicts(repo, project, item):
    repo.update_item(
        project.project_id, item.item_id, expected_version=1, changes={"title": "a"}
    )
    with pytest.raises(ConflictError):
        repo.update_item(
            project.project_id,
            item.item_id,
            expected_version=1,
            changes={"title": "b"},
        )
    assert repo.get_item(project.project_id, item.item_id).title == "a"


def test_update_item_conditional_write_catches_a_race(repo, project, item, monkeypatch):
    """The version check is enforced by DynamoDB, not only by the pre-read."""
    stale = repo.get_item(project.project_id, item.item_id)
    repo.update_item(
        project.project_id, item.item_id, expected_version=1, changes={"title": "a"}
    )
    monkeypatch.setattr(repo, "get_item", lambda *_: stale)
    with pytest.raises(ConflictError):
        repo.update_item(
            project.project_id,
            item.item_id,
            expected_version=1,
            changes={"title": "b"},
        )


def test_update_unknown_item(repo, project):
    with pytest.raises(NotFoundError):
        repo.update_item(project.project_id, "nope", expected_version=1, changes={})


# ------------------------------------------------------------- transitions


def test_transition_succeeds_and_writes_event(repo, project, item, bob):
    moved, event = repo.transition(
        project.project_id,
        item.item_id,
        to="requirements",
        expected_version=1,
        actor=bob,
        reason="Ready to spec",
    )
    assert moved.stage is Stage.REQUIREMENTS
    assert moved.version == 2
    assert repo.get_item(project.project_id, item.item_id) == moved

    assert event.from_stage is Stage.IDEATION
    assert event.to_stage is Stage.REQUIREMENTS
    assert event.actor == bob
    assert event.reason == "Ready to spec"
    assert event.item_version == 2

    history, _ = repo.list_history(project.project_id, item.item_id)
    assert history[0] == event
    assert len(history) == 2


def test_transition_event_keys(repo, ddb, project, item, bob):
    _, event = repo.transition(
        project.project_id,
        item.item_id,
        to=Stage.REQUIREMENTS,
        expected_version=1,
        actor=bob,
    )
    rows = raw_rows(ddb, f"ITEM#{item.item_id}")
    sks = sorted(r["SK"]["S"] for r in rows)
    assert sks == ["EVENT#0000000001", "EVENT#0000000002"]
    (row,) = [r for r in rows if r["SK"]["S"] == "EVENT#0000000002"]
    assert row["eventId"] == {"S": event.event_id}
    assert row["from"] == {"S": "ideation"}
    assert row["to"] == {"S": "requirements"}
    assert row["entity"] == {"S": "stage_event"}
    assert "reason" not in row


def test_stale_expected_version_fails(repo, project, item, alice):
    repo.update_item(
        project.project_id, item.item_id, expected_version=1, changes={"title": "a"}
    )
    with pytest.raises(ConflictError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=alice,
        )
    assert repo.get_item(project.project_id, item.item_id).stage is Stage.IDEATION


def test_concurrent_moves_with_same_version_one_wins(
    repo, project, item, alice, bob, monkeypatch
):
    """Two callers read version 1; the second write must lose, not overwrite.

    The pre-read is stubbed to return the stale item so the race reaches the
    conditional transaction, which is what actually protects us.
    """
    stale = repo.get_item(project.project_id, item.item_id)
    repo.transition(
        project.project_id,
        item.item_id,
        to="requirements",
        expected_version=1,
        actor=alice,
    )
    monkeypatch.setattr(repo, "get_item", lambda *_: stale)
    with pytest.raises(ConflictError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=bob,
        )
    monkeypatch.undo()

    current = repo.get_item(project.project_id, item.item_id)
    assert current.version == 2
    history, _ = repo.list_history(project.project_id, item.item_id)
    assert [e.actor for e in history] == [alice, alice]  # created + alice's move


def test_wrong_from_stage_fails(repo, ddb, project, item, alice, monkeypatch):
    """Same version but a different stage (e.g. edited out of band) is refused."""
    ddb.update_item(
        TableName=TABLE_NAME,
        Key={
            "PK": {"S": f"PROJECT#{project.project_id}"},
            "SK": {"S": f"ITEM#{item.item_id}"},
        },
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "stage"},
        ExpressionAttributeValues={":s": {"S": "requirements"}},
    )
    # The caller still believes the item is in ideation at version 1.
    monkeypatch.setattr(repo, "get_item", lambda *_: item)
    with pytest.raises(ConflictError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=alice,
        )
    monkeypatch.undo()
    history, _ = repo.list_history(project.project_id, item.item_id)
    assert len(history) == 1  # only the created event


def test_transition_is_atomic(repo, ddb, project, item, alice, monkeypatch):
    """If the event write fails, the item update is rolled back too."""
    real_put_event = HarnessRepository._put_event_op

    def colliding_event(self, event):
        op = real_put_event(self, event)
        # Point the event at an existing row so its attribute_not_exists fails.
        op["Put"]["Item"]["PK"] = {"S": f"PROJECT#{project.project_id}"}
        op["Put"]["Item"]["SK"] = {"S": "META"}
        return op

    monkeypatch.setattr(HarnessRepository, "_put_event_op", colliding_event)
    with pytest.raises(ConflictError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=alice,
        )
    monkeypatch.undo()

    current = repo.get_item(project.project_id, item.item_id)
    assert current.stage is Stage.IDEATION
    assert current.version == 1
    history, _ = repo.list_history(project.project_id, item.item_id)
    assert len(history) == 1


@pytest.mark.parametrize(
    ("start", "target", "gate"),
    [
        ("requirements", "feasibility", Gate.REQUIREMENTS),
        ("feasibility", "breakdown", Gate.FEASIBILITY),
        ("breakdown", "execution", Gate.BREAKDOWN),
        ("execution", "done", Gate.ACCEPTANCE),
    ],
)
def test_gated_moves_are_refused(repo, ddb, project, item, alice, start, target, gate):
    ddb.update_item(
        TableName=TABLE_NAME,
        Key={
            "PK": {"S": f"PROJECT#{project.project_id}"},
            "SK": {"S": f"ITEM#{item.item_id}"},
        },
        UpdateExpression="SET #s = :s",
        ExpressionAttributeNames={"#s": "stage"},
        ExpressionAttributeValues={":s": {"S": start}},
    )
    with pytest.raises(GateRequiredError) as exc:
        repo.transition(
            project.project_id,
            item.item_id,
            to=target,
            expected_version=1,
            actor=alice,
        )
    assert exc.value.gate is gate
    assert exc.value.status == 409
    assert exc.value.to_api()["error"] == {
        "code": "GATE_REQUIRED",
        "message": exc.value.message,
        "gate": gate.value,
    }
    assert repo.get_item(project.project_id, item.item_id).version == 1


def test_gated_move_allowed_when_gate_satisfied(repo, project, item, alice):
    repo.transition(
        project.project_id,
        item.item_id,
        to="requirements",
        expected_version=1,
        actor=alice,
    )
    moved, _ = repo.transition(
        project.project_id,
        item.item_id,
        to="feasibility",
        expected_version=2,
        actor=alice,
        satisfied_gates=[Gate.REQUIREMENTS],
    )
    assert moved.stage is Stage.FEASIBILITY


@pytest.mark.parametrize("target", ["ideation", "feasibility", "done", "shipped"])
def test_invalid_moves_are_refused(repo, project, item, alice, target):
    with pytest.raises(InvalidTransitionError):
        repo.transition(
            project.project_id, item.item_id, to=target, expected_version=1, actor=alice
        )


def test_backward_move_requires_reason(repo, project, item, alice):
    repo.transition(
        project.project_id,
        item.item_id,
        to="requirements",
        expected_version=1,
        actor=alice,
    )
    for reason in (None, "", "   "):
        with pytest.raises(ValidationError, match="reason"):
            repo.transition(
                project.project_id,
                item.item_id,
                to="ideation",
                expected_version=2,
                actor=alice,
                reason=reason,
            )
    moved, event = repo.transition(
        project.project_id,
        item.item_id,
        to="ideation",
        expected_version=2,
        actor=alice,
        reason="Needs more thought",
    )
    assert moved.stage is Stage.IDEATION
    assert moved.version == 3
    assert event.reason == "Needs more thought"


def test_reason_length_limit(repo, project, item, alice):
    with pytest.raises(ValidationError):
        repo.transition(
            project.project_id,
            item.item_id,
            to="requirements",
            expected_version=1,
            actor=alice,
            reason="x" * 2001,
        )


def test_transition_unknown_item(repo, project, alice):
    with pytest.raises(NotFoundError):
        repo.transition(
            project.project_id,
            "nope",
            to="requirements",
            expected_version=1,
            actor=alice,
        )


# ----------------------------------------------------------------- history


def test_history_is_newest_first_and_paginated(ddb, project, alice):
    times = iter(
        datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=s)
        for s in range(100)
    )
    repo = HarnessRepository(TABLE_NAME, client=ddb, clock=lambda: next(times))
    item, _ = repo.create_item(
        project.project_id, type="feature", title="x", actor=alice
    )
    version = 1
    for target, reason in [
        ("requirements", None),
        ("ideation", "back"),
        ("requirements", None),
    ]:
        repo.transition(
            project.project_id,
            item.item_id,
            to=target,
            expected_version=version,
            actor=alice,
            reason=reason,
        )
        version += 1

    page1, cursor = repo.list_history(project.project_id, item.item_id, limit=3)
    page2, cursor2 = repo.list_history(
        project.project_id, item.item_id, limit=3, cursor=cursor
    )
    events = page1 + page2
    assert cursor2 is None or page2 == []
    assert [e.item_version for e in events] == [4, 3, 2, 1]
    assert [e.at for e in events] == sorted((e.at for e in events), reverse=True)
    assert events[-1].from_stage is None


def test_history_order_does_not_depend_on_the_clock(ddb, project, alice):
    """Events in the same millisecond, or from a clock that runs behind,
    still come back newest first."""
    frozen = datetime(2026, 1, 1, tzinfo=timezone.utc)
    times = iter([frozen, frozen, frozen - timedelta(seconds=5)])
    repo = HarnessRepository(TABLE_NAME, client=ddb, clock=lambda: next(times))
    item, _ = repo.create_item(project.project_id, type="bug", title="x", actor=alice)
    for version, (target, reason) in enumerate(
        [("requirements", None), ("ideation", "back")], start=1
    ):
        repo.transition(
            project.project_id,
            item.item_id,
            to=target,
            expected_version=version,
            actor=alice,
            reason=reason,
        )
    history, _ = repo.list_history(project.project_id, item.item_id)
    assert [e.item_version for e in history] == [3, 2, 1]


def test_list_history_rejects_cursors_it_did_not_issue(repo, project, item, alice):
    other, _ = repo.create_item(
        project.project_id, type="bug", title="other", actor=alice
    )
    for key in [
        {"PK": f"ITEM#{other.item_id}", "SK": "EVENT#0000000001"},
        {"PK": f"ITEM#{item.item_id}", "SK": "META"},
        {"PK": f"ITEM#{item.item_id}"},
        {
            "PK": f"PROJECT#{project.project_id}",
            "SK": "META",
            "GSI1PK": "PROJECTS",
            "GSI1SK": f"payments#{project.project_id}",
        },
    ]:
        with pytest.raises(ValidationError, match="cursor"):
            repo.list_history(
                project.project_id, item.item_id, cursor=encode_cursor(key)
            )


def test_principal_types(repo, project):
    agent = Principal(type="agent", id="requirements-agent")
    item, event = repo.create_item(
        project.project_id, type="feature", title="x", actor=agent
    )
    assert item.created_by == agent
    assert event.actor == agent
    with pytest.raises(Exception):
        Principal(type="robot", id="x")
