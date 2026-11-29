# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Every allowed and refused stage move."""

import itertools

import pytest
from harness_core.stages import (
    FORWARD_MOVES,
    INITIAL_STAGE,
    STAGE_ORDER,
    Gate,
    Stage,
    TransitionOutcome,
    evaluate_transition,
)

S = Stage

EXPECTED_GATES = {
    (S.REQUIREMENTS, S.FEASIBILITY): Gate.REQUIREMENTS,
    (S.FEASIBILITY, S.BREAKDOWN): Gate.FEASIBILITY,
    (S.BREAKDOWN, S.EXECUTION): Gate.BREAKDOWN,
    (S.EXECUTION, S.DONE): Gate.ACCEPTANCE,
}

ALL_PAIRS = list(itertools.product(Stage, Stage))


def expected_outcome(src: Stage, dst: Stage) -> TransitionOutcome:
    i, j = STAGE_ORDER.index(src), STAGE_ORDER.index(dst)
    if i == j:
        return TransitionOutcome.INVALID
    if j < i:
        return TransitionOutcome.OK
    if j > i + 1:
        return TransitionOutcome.INVALID
    if (src, dst) in EXPECTED_GATES:
        return TransitionOutcome.GATE_REQUIRED
    return TransitionOutcome.OK


def test_stage_order_and_initial_stage():
    assert [s.value for s in STAGE_ORDER] == [
        "ideation",
        "requirements",
        "feasibility",
        "breakdown",
        "execution",
        "done",
    ]
    assert INITIAL_STAGE is S.IDEATION


def test_forward_move_table_matches_design():
    assert FORWARD_MOVES == {(S.IDEATION, S.REQUIREMENTS): None, **EXPECTED_GATES}


@pytest.mark.parametrize(("src", "dst"), ALL_PAIRS, ids=lambda s: s.value)
def test_every_pair_with_no_gates_satisfied(src, dst):
    decision = evaluate_transition(src, dst)
    assert decision.outcome is expected_outcome(src, dst)
    assert decision.from_stage is src
    assert decision.to_stage is dst
    assert decision.message or decision.ok

    if decision.outcome is TransitionOutcome.GATE_REQUIRED:
        assert decision.gate is EXPECTED_GATES[(src, dst)]
        assert decision.gate.value in decision.message
    else:
        assert decision.gate is None

    is_backward = STAGE_ORDER.index(dst) < STAGE_ORDER.index(src)
    assert decision.reason_required is is_backward
    assert decision.is_backward is is_backward


def test_only_ungated_forward_move_is_ideation_to_requirements():
    allowed_forward = [
        (src, dst)
        for src, dst in ALL_PAIRS
        if evaluate_transition(src, dst).ok
        and STAGE_ORDER.index(dst) > STAGE_ORDER.index(src)
    ]
    assert allowed_forward == [(S.IDEATION, S.REQUIREMENTS)]


@pytest.mark.parametrize(("move", "gate"), EXPECTED_GATES.items())
def test_gated_move_allowed_once_its_gate_is_satisfied(move, gate):
    src, dst = move
    decision = evaluate_transition(src, dst, satisfied_gates=frozenset({gate}))
    assert decision.ok
    assert decision.gate is gate
    assert not decision.reason_required


@pytest.mark.parametrize(("move", "gate"), EXPECTED_GATES.items())
def test_other_gates_do_not_unlock_a_move(move, gate):
    others = frozenset(Gate) - {gate}
    decision = evaluate_transition(*move, satisfied_gates=others)
    assert decision.outcome is TransitionOutcome.GATE_REQUIRED
    assert decision.gate is gate


def test_satisfied_gates_never_allow_skipping_a_stage():
    decision = evaluate_transition(
        S.IDEATION, S.FEASIBILITY, satisfied_gates=frozenset(Gate)
    )
    assert decision.outcome is TransitionOutcome.INVALID


def test_accepts_plain_strings():
    assert evaluate_transition("ideation", "requirements").ok


def test_unknown_target_stage_is_invalid():
    decision = evaluate_transition("ideation", "shipped")
    assert decision.outcome is TransitionOutcome.INVALID
    assert decision.to_stage is None
    assert "shipped" in decision.message


def test_unknown_current_stage_raises():
    with pytest.raises(ValueError):
        evaluate_transition("limbo", "ideation")
