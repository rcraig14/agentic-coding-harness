# Harness Data Model

The harness keeps projects, linked repos, work items and their stage history in one DynamoDB table (single-table design). This page describes the keys, the attributes and the access patterns. The domain code that reads and writes the table is the `harness_core` package in [`infra-cdk/lambdas/harness-core`](../infra-cdk/lambdas/harness-core). Use it rather than reading or writing the table directly, because it enforces the stage machine and the version checks.

## Data map

### Entities and relationships

A project has repos and work items. Each work item has a history of stage events. The history starts with the event written when the item is created. In this diagram, `PK` and `FK` mark logical identifiers and references. They aren't the table's `PK` attribute, which the next diagram shows.

```mermaid
erDiagram
    PROJECT ||--o{ REPO : "links"
    PROJECT ||--o{ WORK_ITEM : "contains"
    WORK_ITEM ||--|{ STAGE_EVENT : "history"

    PROJECT {
        string projectId PK "ULID"
        string name "1-200 chars"
        string description
        map createdBy "Principal"
        string createdAt
        string updatedAt
    }
    REPO {
        string repoId PK "ULID"
        string projectId FK
        string provider "github or gitlab"
        string owner
        string name
        string defaultBranch "default main"
        string url "derived"
        map createdBy "Principal"
        string createdAt
    }
    WORK_ITEM {
        string itemId PK "ULID"
        string projectId FK
        string type "feature or bug"
        string title
        string description
        string stage "changes only via transition"
        map owner "Principal, optional"
        string blockedOn "optional"
        map createdBy "Principal"
        string createdAt
        string lastActivityAt
        number version "optimistic lock"
    }
    STAGE_EVENT {
        string eventId PK "ULID"
        string itemId FK
        string projectId FK
        string from "absent on create"
        string to
        map actor "Principal"
        string reason "required going back"
        number itemVersion "version after move"
        string at
    }
```

### How the entities sit in the table

Everything is in one table. A project's partition holds the project row, its repos and its work items, so one query returns the whole board. Each work item's history is in a partition of its own, keyed by item ID. `GSI1` collects every project under one key so they can be listed by name.

```mermaid
flowchart LR
    subgraph TABLE["Table: stack-harness"]
        direction TB
        subgraph PP["PK = PROJECT‹projectId›"]
            direction TB
            META["SK = META<br/><b>Project</b>"]
            REPO1["SK = REPO‹repoId›<br/><b>Repo</b>"]
            ITEM1["SK = ITEM‹itemId›<br/><b>Work item</b>"]
        end
        subgraph IP["PK = ITEM‹itemId›"]
            direction TB
            EV2["SK = EVENT‹at›‹eventId›<br/><b>Stage event</b> (newest)"]
            EV1["SK = EVENT‹at›‹eventId›<br/><b>Stage event</b> (created)"]
        end
    end

    subgraph GSI["GSI1"]
        GP["GSI1PK = PROJECTS<br/>GSI1SK = ‹lower name›‹projectId›"]
    end

    META -. "projected into" .-> GP
    ITEM1 -- "history in" --> IP
```

In the real keys, the parts are separated by `#`, for example `PROJECT#01JD…`, `EVENT#2026-01-02T03:04:05.678Z#01JD…` and `payments#01JD…`. The diagram leaves the `#` out because Mermaid treats it as a special character.

### Example rows

These are the rows for the M0 demo: project "Payments" with two linked repos and one feature that has moved to Requirements. IDs are shortened.

| PK | SK | entity | Other attributes |
|---|---|---|---|
| `PROJECT#01JPAY` | `META` | project | `name=Payments`, `GSI1PK=PROJECTS`, `GSI1SK=payments#01JPAY` |
| `PROJECT#01JPAY` | `REPO#01JR1` | repo | `provider=github`, `owner=org`, `name=payments-api`, `defaultBranch=main` |
| `PROJECT#01JPAY` | `REPO#01JR2` | repo | `provider=github`, `owner=org`, `name=payments-web`, `defaultBranch=main` |
| `PROJECT#01JPAY` | `ITEM#01JF1` | item | `type=feature`, `title=Refunds`, `stage=requirements`, `version=2` |
| `PROJECT#01JPAY` | `ITEM#01JB1` | item | `type=bug`, `title=Rounding error`, `stage=ideation`, `version=1` |
| `ITEM#01JF1` | `EVENT#2026-01-02T10:00:00.000Z#01JE1` | stage_event | `to=ideation`, `reason=Created`, `itemVersion=1` |
| `ITEM#01JF1` | `EVENT#2026-01-02T10:05:00.000Z#01JE2` | stage_event | `from=ideation`, `to=requirements`, `itemVersion=2` |
| `ITEM#01JB1` | `EVENT#2026-01-02T10:01:00.000Z#01JE3` | stage_event | `to=ideation`, `reason=Created`, `itemVersion=1` |

- The board reads rows 4 and 5 with one query on `PK=PROJECT#01JPAY` (`begins_with(SK, "ITEM#")`).
- The feature's history reads rows 6 and 7 with one query on `PK=ITEM#01JF1`, in reverse order so the newest comes first.

### Stage flow

```mermaid
stateDiagram-v2
    direction LR
    [*] --> ideation : create
    ideation --> requirements : no gate
    requirements --> feasibility : gate requirements
    feasibility --> breakdown : gate feasibility
    breakdown --> execution : gate breakdown
    execution --> done : gate acceptance
    done --> [*]
    note right of done
        Any stage can move back to an earlier
        stage, as long as a reason is given.
        In M0 every gated move returns
        409 GATE_REQUIRED.
    end note
```

## Table

| Setting | Value |
|---|---|
| Name | `${stack_name_base}-harness` (published to SSM as `/${stack_name_base}/harness-table-name` and as the `HarnessTableName` stack output) |
| Keys | `PK` (string, partition), `SK` (string, sort) |
| Billing | On-demand |
| Point-in-time recovery | On |
| Encryption | AWS managed |
| Indexes | `GSI1` (`GSI1PK`, `GSI1SK`), projection `ALL` |
| CDK | [`infra-cdk/lib/harness-construct.ts`](../infra-cdk/lib/harness-construct.ts) |

## Entities and keys

| Entity | PK | SK | GSI1PK / GSI1SK |
|---|---|---|---|
| Project | `PROJECT#<projectId>` | `META` | `PROJECTS` / `<lower(name)>#<projectId>` |
| Repo | `PROJECT#<projectId>` | `REPO#<repoId>` | |
| Work item | `PROJECT#<projectId>` | `ITEM#<itemId>` | |
| Stage event | `ITEM#<itemId>` | `EVENT#<isoTs>#<eventId>` | |

- **IDs** are [ULIDs](https://github.com/ulid/spec): 26 characters that sort by creation time.
- **Timestamps** are ISO 8601 UTC strings with millisecond precision and a `Z`, for example `2026-01-02T03:04:05.678Z`. They're fixed width, so they sort in time order as strings. The stage event sort key depends on this.
- Every row also has an `entity` attribute (`project`, `repo`, `item` or `stage_event`), which makes the table easier to read in the console and to export.
- Attribute names are camelCase, which matches the API.
- `GSI1SK` uses the lower-cased name, so project lists sort case-insensitively. The project ID suffix keeps two projects with the same name apart.

### Project

| Attribute | Type | Notes |
|---|---|---|
| `projectId` | string | ULID |
| `name` | string | 1–200 characters |
| `description` | string | Up to 10,000 characters, defaults to `""` |
| `createdBy` | map | Principal (see below) |
| `createdAt`, `updatedAt` | string | ISO timestamps |

### Repo

M0 stores only the coordinates of a repo. It doesn't store credentials. The Git app integration arrives in M2.

| Attribute | Type | Notes |
|---|---|---|
| `repoId`, `projectId` | string | |
| `provider` | string | `github` or `gitlab` |
| `owner` | string | Org or user. GitLab nested groups are allowed (`group/subgroup`) |
| `name` | string | Repo name |
| `defaultBranch` | string | Defaults to `main` |
| `url` | string | Derived from provider, owner and name |
| `createdBy`, `createdAt` | | |

The same `provider` + `owner/name` can only be linked to a project once. The comparison isn't case-sensitive.

### Work item

| Attribute | Type | Notes |
|---|---|---|
| `itemId`, `projectId` | string | |
| `type` | string | `feature` or `bug` |
| `title` | string | 1–300 characters |
| `description` | string | Up to 10,000 characters |
| `stage` | string | See [Stages](#stages). Changes only through a transition |
| `owner` | map, optional | Principal |
| `blockedOn` | string, optional | Free text: what the item is waiting for |
| `createdBy`, `createdAt` | | |
| `lastActivityAt` | string | Updated on every write to the item |
| `version` | number | Starts at 1 and goes up by 1 on every write. Used for optimistic concurrency |

### Stage event

The audit trail of a work item. Events are never updated or deleted.

| Attribute | Type | Notes |
|---|---|---|
| `eventId`, `itemId`, `projectId` | string | |
| `from` | string, optional | The previous stage. Absent on the event written when the item is created |
| `to` | string | The new stage |
| `actor` | map | Principal who made the move |
| `reason` | string, optional | Required for backward moves. Up to 2,000 characters |
| `itemVersion` | number | The item's `version` after the move |
| `at` | string | ISO timestamp, also used in the sort key |

### Principal

`{type: "human" | "agent", id: string}`. For people, `id` is the Cognito `sub`. Agents get stable IDs when they arrive in M1.

## Stages

The backend owns the stage machine (`harness_core/stages.py`):

```
ideation → requirements          allowed (no gate)
requirements → feasibility       GATE: requirements
feasibility → breakdown          GATE: feasibility
breakdown → execution            GATE: breakdown
execution → done                 GATE: acceptance
any stage → an earlier stage     allowed, reason required
```

Every other move is invalid: staying in the same stage, skipping a stage going forward, or an unknown stage. Until the gate engine ships in M1, no gate is ever satisfied, so every gated move is refused with `GATE_REQUIRED`. `evaluate_transition` already takes a `satisfied_gates` argument that the gate engine will fill in.

## Access patterns

| # | Pattern | Operation |
|---|---|---|
| 1 | List projects by name | `Query` GSI1, `GSI1PK = PROJECTS`, paginated |
| 2 | Get a project | `GetItem` `PK=PROJECT#id, SK=META` |
| 3 | List a project's repos | `Query` `PK=PROJECT#id, begins_with(SK, "REPO#")` |
| 4 | Board: all items in a project | `Query` `PK=PROJECT#id, begins_with(SK, "ITEM#")`, grouped by stage on the client |
| 5 | Get a work item | `GetItem` `PK=PROJECT#pid, SK=ITEM#iid` |
| 6 | Item history, newest first | `Query` `PK=ITEM#id, begins_with(SK, "EVENT#")`, `ScanIndexForward=false`, paginated |
| 7 | Create a project | `PutItem` with `attribute_not_exists(PK)` |
| 8 | Link a repo | `TransactWriteItems`: check the project exists, put the repo |
| 9 | Create a work item | `TransactWriteItems`: check the project exists, put the item, put the "created" stage event |
| 10 | Edit a work item | `UpdateItem` with `version = :expected`, increments `version` |
| 11 | Move a work item | `TransactWriteItems` (see below) |

Because items live under their project's partition, a request for an item always has to name the right project. An item ID used with the wrong project ID returns `NOT_FOUND`.

### Moving a work item

`HarnessRepository.transition` does this:

1. It reads the item. If it doesn't exist, the result is `NOT_FOUND`. If its `version` isn't the caller's `expectedVersion`, the result is `CONFLICT`.
2. It asks the stage machine. An invalid move returns `INVALID_TRANSITION`, and a gated move returns `GATE_REQUIRED` with the gate's name. A backward move without a reason returns `VALIDATION`.
3. It writes one `TransactWriteItems` with two parts:
   - an `Update` of the item that sets `stage`, increments `version` and sets `lastActivityAt`, on the condition `stage = :from AND version = :expected`
   - a `Put` of the stage event, on the condition `attribute_not_exists(PK)`
4. If the transaction is cancelled, nothing was written, and the result is `CONFLICT` (or `NOT_FOUND` if the item was deleted in the meantime).

The condition in step 3 is what protects concurrent moves. If two callers both read version 3, only the first write succeeds, and the second gets `CONFLICT` instead of overwriting the first.

## Errors

`harness_core.errors` defines one exception per API error code. Each one carries its HTTP status and renders itself as `{"error": {"code", "message"}}`:

| Exception | Code | Status |
|---|---|---|
| `ValidationError` | `VALIDATION` | 400 |
| `InvalidTransitionError` | `INVALID_TRANSITION` | 400 |
| `ForbiddenError` | `FORBIDDEN` | 403 |
| `NotFoundError` | `NOT_FOUND` | 404 |
| `ConflictError` | `CONFLICT` | 409 |
| `GateRequiredError` | `GATE_REQUIRED` | 409, and the body also has `gate` |

## Adding entities later

New entities that belong to a work item, such as requirement versions, sign-offs and stories, go under new sort key prefixes on `PK=ITEM#<itemId>`, for example `REQV#<version>` or `SIGNOFF#<gate>#<ts>`. Existing queries filter on their own prefix, so new prefixes don't need a migration.

## Running the tests

```bash
pip install -r infra-cdk/lambdas/harness-core/requirements-dev.txt
pytest tests/unit/harness
cd infra-cdk && npx jest test/harness-construct.test.ts
```

The repository tests run against [moto](https://github.com/getmoto/moto), so they don't need AWS credentials.
