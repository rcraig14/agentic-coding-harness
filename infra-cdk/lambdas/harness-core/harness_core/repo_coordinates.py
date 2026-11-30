"""Validation for repo owners, repo names and branch names.

These values end up in URLs and, from M2, in git commands, so anything that
could be read as a path traversal (``..``) or as a command-line option (a
leading ``-``) is refused, even where a provider might accept it.
"""

import re

_PATH_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_BRANCH_CHARACTERS = re.compile(r"^[A-Za-z0-9._/-]+$")


def validate_repo_name(value: str) -> str:
    """Check a repo name such as ``payments-api``.

    Args:
        value: The repo name, without the owner.

    Returns:
        The value, unchanged.

    Raises:
        ValueError: if it has characters other than letters, digits, ``.``,
            ``-`` and ``_``, or is made only of dots.
    """
    _validate_path_segment(value, allow_leading_hyphen=True)
    return value


def validate_repo_owner(value: str) -> str:
    """Check a repo owner: a user, an org, or a GitLab group path.

    GitLab groups can be nested, so ``group/subgroup`` is allowed. GitHub and
    GitLab don't allow an account or group name to start with ``-``.

    Args:
        value: The owner.

    Returns:
        The value, unchanged.

    Raises:
        ValueError: if any ``/``-separated segment is empty, made only of
            dots, starts with ``-`` or has other characters than letters,
            digits, ``.``, ``-`` and ``_``.
    """
    for segment in value.split("/"):
        _validate_path_segment(segment, allow_leading_hyphen=False)
    return value


def validate_branch_name(value: str) -> str:
    """Check a branch name against git's ref-name rules (``git check-ref-format``).

    Only letters, digits, ``.``, ``-``, ``_`` and ``/`` are allowed, which
    already rules out spaces, ``~ ^ : ? * [ \\`` and ``@{``.

    Args:
        value: The branch name, such as ``main`` or ``release/2026-01``.

    Returns:
        The value, unchanged.

    Raises:
        ValueError: if git would refuse it as a branch name, or it starts
            with ``-``.
    """
    if not _BRANCH_CHARACTERS.match(value):
        raise ValueError("may only contain letters, digits, '.', '-', '_' and '/'")
    if value.startswith("-"):
        raise ValueError("must not start with '-'")
    if value.startswith("/") or value.endswith("/") or "//" in value:
        raise ValueError("must not start or end with '/', or contain '//'")
    if ".." in value:
        raise ValueError("must not contain '..'")
    if value.endswith("."):
        raise ValueError("must not end with '.'")
    for component in value.split("/"):
        if component.startswith("."):
            raise ValueError("no '/'-separated part may start with '.'")
        if component.endswith(".lock"):
            raise ValueError("no '/'-separated part may end with '.lock'")
    return value


def _validate_path_segment(segment: str, *, allow_leading_hyphen: bool) -> None:
    if not _PATH_SEGMENT.match(segment):
        raise ValueError(
            "may only contain letters, digits, '.', '-' and '_', "
            "and no part may be empty"
        )
    if set(segment) == {"."}:
        raise ValueError("must not be made only of dots")
    if not allow_leading_hyphen and segment.startswith("-"):
        raise ValueError("must not start with '-'")
