"""Single-table key layout. See docs/HARNESS_DATA_MODEL.md.

| Entity            | PK                   | SK                                   |
|-------------------|----------------------|--------------------------------------|
| Project           | PROJECT#<projectId>  | META                                 |
| Repo              | PROJECT#<projectId>  | REPO#<repoId>                        |
| Repo name claim   | PROJECT#<projectId>  | REPONAME#<provider>#<lower(owner/name)> |
| Work item         | PROJECT#<projectId>  | ITEM#<itemId>                        |
| Stage event       | ITEM#<itemId>        | EVENT#<zero-padded itemVersion>      |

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
REPO_NAME_CLAIM_PREFIX = "REPONAME#"
EVENT_PREFIX = "EVENT#"
META = "META"
PROJECTS_GSI1PK = "PROJECTS"

ITEM_VERSION_DIGITS = 10


def project_pk(project_id: str) -> str:
    return f"{PROJECT_PREFIX}{project_id}"


def project_key(project_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: META}


def repo_key(project_id: str, repo_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: f"{REPO_PREFIX}{repo_id}"}


def repo_name_claim_key(
    project_id: str, provider: str, owner: str, name: str
) -> dict[str, str]:
    """The row that makes ``provider`` + ``owner/name`` unique within a project.

    Owner and name can't contain ``#`` (see repo_coordinates), so the key is
    unambiguous.
    """
    full_name = f"{owner}/{name}".lower()
    return {
        PK: project_pk(project_id),
        SK: f"{REPO_NAME_CLAIM_PREFIX}{provider}#{full_name}",
    }


def item_key(project_id: str, item_id: str) -> dict[str, str]:
    return {PK: project_pk(project_id), SK: f"{ITEM_PREFIX}{item_id}"}


def item_pk(item_id: str) -> str:
    return f"{ITEM_PREFIX}{item_id}"


def event_key(item_id: str, item_version: int) -> dict[str, str]:
    """Stage events sort by the item version they produced.

    Versions are unique per item and strictly increasing (each one is written
    under a version-checked condition), so they order the history exactly.
    Timestamps don't: two events can share a millisecond, and Lambda clocks
    can disagree.
    """
    return {
        PK: item_pk(item_id),
        SK: f"{EVENT_PREFIX}{item_version:0{ITEM_VERSION_DIGITS}d}",
    }


def project_gsi1(name: str, project_id: str) -> dict[str, str]:
    return {GSI1PK: PROJECTS_GSI1PK, GSI1SK: f"{name.lower()}#{project_id}"}
