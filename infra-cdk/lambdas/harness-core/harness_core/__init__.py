# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Domain core shared by the harness Lambdas.

- ``models``: pydantic models for Project, Repo, WorkItem and StageEvent
- ``stages``: the backend-owned stage machine
- ``repository``: DynamoDB access, including the version-checked transition
- ``errors``: typed errors that carry their API error code and HTTP status

See docs/HARNESS_DATA_MODEL.md.
"""

from .errors import (
    ConflictError,
    ForbiddenError,
    GateRequiredError,
    HarnessError,
    InvalidTransitionError,
    NotFoundError,
    ValidationError,
)
from .models import Principal, Project, Repo, StageEvent, WorkItem
from .repository import HarnessRepository
from .stages import (
    INITIAL_STAGE,
    Gate,
    Stage,
    TransitionDecision,
    TransitionOutcome,
    evaluate_transition,
)

__all__ = [
    "INITIAL_STAGE",
    "ConflictError",
    "ForbiddenError",
    "Gate",
    "GateRequiredError",
    "HarnessError",
    "HarnessRepository",
    "InvalidTransitionError",
    "NotFoundError",
    "Principal",
    "Project",
    "Repo",
    "Stage",
    "StageEvent",
    "TransitionDecision",
    "TransitionOutcome",
    "ValidationError",
    "WorkItem",
    "evaluate_transition",
]
