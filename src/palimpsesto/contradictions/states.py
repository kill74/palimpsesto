"""Contradiction lifecycle state machine (PALIMPSESTO.md §7).

candidata -> descartada | pendente
pendente  -> confirmada | rejeitada
confirmada-> resolvida | pendente  (reabrir confirmada -> pendente)
resolvida -> (terminal)
descartada-> (terminal)
rejeitada -> (terminal)

Invalid transition -> raises `InvalidTransitionError`.
`resolvida` is set when one of the versions is no longer valid (see
`resolve_if_inactive`).
"""

from __future__ import annotations

from palimpsesto.db.models import ContradictionStatus

# Allowed transitions (source -> set of targets).
VALID_TRANSITIONS: dict[ContradictionStatus, set[ContradictionStatus]] = {
    ContradictionStatus.CANDIDATA: {ContradictionStatus.DESCARTADA, ContradictionStatus.PENDENTE},
    ContradictionStatus.PENDENTE: {ContradictionStatus.CONFIRMADA, ContradictionStatus.REJEITADA},
    ContradictionStatus.CONFIRMADA: {
        ContradictionStatus.RESOLVIDA,
        ContradictionStatus.PENDENTE,
    },  # reabrir
    ContradictionStatus.DESCARTADA: set(),
    ContradictionStatus.REJEITADA: set(),
    ContradictionStatus.RESOLVIDA: set(),
}


class InvalidTransitionError(Exception):
    """Raised when a contradiction state transition is not allowed."""


def can_transition(current: ContradictionStatus, target: ContradictionStatus) -> bool:
    """Whether `current -> target` is a valid transition."""
    return target in VALID_TRANSITIONS.get(current, set())


def assert_transition(current: ContradictionStatus, target: ContradictionStatus) -> None:
    """Raise `InvalidTransitionError` if `current -> target` is invalid."""
    if current == target:
        return  # idempotent no-op
    if not can_transition(current, target):
        raise InvalidTransitionError(
            f"Invalid contradiction transition: {current.value} -> {target.value}"
        )


def transition(current: ContradictionStatus, target: ContradictionStatus) -> ContradictionStatus:
    """Validate and return `target`; raise on invalid transition."""
    assert_transition(current, target)
    return target


def reopen(current: ContradictionStatus) -> ContradictionStatus:
    """Reabrir confirmada -> pendente. Others -> error."""
    if current != ContradictionStatus.CONFIRMADA:
        raise InvalidTransitionError(f"Only confirmada can reopen; got {current.value}")
    return ContradictionStatus.PENDENTE


__all__ = [
    "VALID_TRANSITIONS",
    "InvalidTransitionError",
    "assert_transition",
    "can_transition",
    "reopen",
    "transition",
]
