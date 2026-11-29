# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""The work item stage machine.

The backend owns this. A work item's stage only changes through a transition
that this module has approved:

    ideation     -> requirements   allowed (no gate)
    requirements -> feasibility    GATE: requirements
    feasibility  -> breakdown      GATE: feasibility
    breakdown    -> execution      GATE: breakdown
    execution    -> done           GATE: acceptance
    any stage    -> earlier stage  allowed, reason required (rejection path)

Anything else (staying put, skipping a stage forward, an unknown stage) is
invalid. Until the gate engine ships (M1) no gate is ever satisfied, so every
gated move is refused; the engine will pass the gates it has signed off in
``satisfied_gates``.
"""

from dataclasses import dataclass
from enum import Enum


class Stage(str, Enum):
    IDEATION = "ideation"
    REQUIREMENTS = "requirements"
    FEASIBILITY = "feasibility"
    BREAKDOWN = "breakdown"
    EXECUTION = "execution"
    DONE = "done"


class Gate(str, Enum):
    REQUIREMENTS = "requirements"
    FEASIBILITY = "feasibility"
    BREAKDOWN = "breakdown"
    ACCEPTANCE = "acceptance"


class TransitionOutcome(str, Enum):
    OK = "ok"
    GATE_REQUIRED = "gate_required"
    INVALID = "invalid"


STAGE_ORDER: tuple[Stage, ...] = tuple(Stage)

INITIAL_STAGE = Stage.IDEATION

# Forward moves, keyed by (from, to). None means the move needs no gate.
FORWARD_MOVES: dict[tuple[Stage, Stage], Gate | None] = {
    (Stage.IDEATION, Stage.REQUIREMENTS): None,
    (Stage.REQUIREMENTS, Stage.FEASIBILITY): Gate.REQUIREMENTS,
    (Stage.FEASIBILITY, Stage.BREAKDOWN): Gate.FEASIBILITY,
    (Stage.BREAKDOWN, Stage.EXECUTION): Gate.BREAKDOWN,
    (Stage.EXECUTION, Stage.DONE): Gate.ACCEPTANCE,
}


@dataclass(frozen=True)
class TransitionDecision:
    """The stage machine's answer for one proposed move.

    Attributes:
        outcome: ok, gate_required or invalid.
        from_stage: The stage the item is in.
        to_stage: The requested stage (None if it isn't a known stage).
        gate: For gate_required (and for an ok gated move), the gate involved.
        reason_required: True for backward moves; the caller must supply a
            non-empty reason before writing the transition.
        message: Human-readable explanation, suitable for an API error.
    """

    outcome: TransitionOutcome
    from_stage: Stage
    to_stage: Stage | None
    gate: Gate | None = None
    reason_required: bool = False
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome is TransitionOutcome.OK

    @property
    def is_backward(self) -> bool:
        return self.to_stage is not None and stage_index(self.to_stage) < stage_index(
            self.from_stage
        )


def stage_index(stage: Stage) -> int:
    return STAGE_ORDER.index(stage)


def evaluate_transition(
    from_stage: Stage | str,
    to_stage: Stage | str,
    satisfied_gates: frozenset[Gate] = frozenset(),
) -> TransitionDecision:
    """Decide whether an item may move from ``from_stage`` to ``to_stage``.

    Args:
        from_stage: The item's current stage.
        to_stage: The requested stage.
        satisfied_gates: Gates that have been signed off for this item. Always
            empty in M0.

    Returns:
        A TransitionDecision. This never raises for a bad ``to_stage``; it
        returns an invalid decision instead, so callers can map it to an error.
    """
    current = Stage(from_stage)
    try:
        target = Stage(to_stage)
    except ValueError:
        return TransitionDecision(
            outcome=TransitionOutcome.INVALID,
            from_stage=current,
            to_stage=None,
            message=f"Unknown stage '{to_stage}'",
        )

    if target is current:
        return TransitionDecision(
            outcome=TransitionOutcome.INVALID,
            from_stage=current,
            to_stage=target,
            message=f"Item is already in '{current.value}'",
        )

    if stage_index(target) < stage_index(current):
        return TransitionDecision(
            outcome=TransitionOutcome.OK,
            from_stage=current,
            to_stage=target,
            reason_required=True,
            message=f"Moving back from '{current.value}' to '{target.value}'",
        )

    if (current, target) not in FORWARD_MOVES:
        return TransitionDecision(
            outcome=TransitionOutcome.INVALID,
            from_stage=current,
            to_stage=target,
            message=(
                f"Cannot move from '{current.value}' to '{target.value}': "
                "items move forward one stage at a time"
            ),
        )

    gate = FORWARD_MOVES[(current, target)]
    if gate is not None and gate not in satisfied_gates:
        return TransitionDecision(
            outcome=TransitionOutcome.GATE_REQUIRED,
            from_stage=current,
            to_stage=target,
            gate=gate,
            message=(
                f"Moving from '{current.value}' to '{target.value}' needs a "
                f"{gate.value} sign-off"
            ),
        )

    return TransitionDecision(
        outcome=TransitionOutcome.OK,
        from_stage=current,
        to_stage=target,
        gate=gate,
    )
