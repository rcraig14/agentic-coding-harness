# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Single-table key layout. See docs/HARNESS_DATA_MODEL.md.

| Entity      | PK                   | SK                              |
|-------------|----------------------|---------------------------------|
| Project     | PROJECT#<projectId>  | META                            |
| Repo        | PROJECT#<projectId>  | REPO#<repoId>                   |
| Work item   | PROJECT#<projectId>  | ITEM#<itemId>                   |
| Stage event | ITEM#<itemId>        | EVENT#<isoTs>#<eventId>         |

Projects are also on GSI1 (GSI1PK=PROJECTS, GSI1SK=<lower(name)>#<projectId>)
so they can be listed by name.
"""

PK = "PK"
SK = "SK"
GSI1 = "GSI1"
GSI1PK = "GSI1PK"
GSI1SK = "GSI1SK"

PROJECT_PREFIX = "PROJECT#"
ITEM_PREFIX = "ITEM#"
REPO_PREFIX = "REPO#"
EVENT_PREFIX = "EVENT#"
META = "META"
PROJECTS_GSI1PK = "PROJECTS"

# Attributes that hold keys or bookkeeping, not entity data.
KEY_ATTRIBUTES = frozenset({PK, SK, GSI1PK, GSI1SK, "entity"})


def project_pk(project_id: str) -> str:
    return f"{PROJECT_PREFIX}{project_id}"


def project_key(project_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: META}


def repo_key(project_id: str, repo_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: f"{REPO_PREFIX}{repo_id}"}


def item_key(project_id: str, item_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: f"{ITEM_PREFIX}{item_id}"}


def item_pk(item_id: str) -> str:
    return f"{ITEM_PREFIX}{item_id}"


def event_key(item_id: str, at_iso: str, event_id: str) -> dict[str, str]:
    return {PK: item_pk(item_id), SK: f"{EVENT_PREFIX}{at_iso}#{event_id}"}


def project_gsi1(name: str, project_id: str) -> dict[str, str]:
    return {GSI1PK: PROJECTS_GSI1PK, GSI1SK: f"{name.lower()}#{project_id}"}
