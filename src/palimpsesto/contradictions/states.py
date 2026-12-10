"""Contradiction lifecycle state machine (PALIMPSESTO.md §7).

Allowed transitions (`VALID_TRANSITIONS`):

    candidata  -> descartada | pendente
    pendente   -> confirmada | rejeitada
    confirmada -> resolvida | pendente   (reopen: confirmada -> pendente)
    resolvida / descartada / rejeitada -> (terminal, no outgoing edges)

Semantics and invariants:

- `can_transition` is the pure predicate over `VALID_TRANSITIONS`
  (False for unknown sources and for same-state pairs).
- `assert_transition`/`transition` additionally treat a same-state
  "transition" as an idempotent no-op, so replayed updates are safe
  even though `can_transition(x, x)` is False — callers that probe
  with `can_transition` must not mistake that asymmetry for an error.
- Anything else raises `InvalidTransitionError` naming both states.
- `reopen` is the dedicated confirmada -> pendente path; it rejects
  every other source state explicitly.
- `resolvida` is meant to be set when one of the contradicting
  versions is no longer valid at the current `as_of`; no helper in
  this module performs that sweep (an earlier draft referenced a
  `resolve_if_inactive` helper that does not exist here).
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
    """Return True iff `current -> target` is in `VALID_TRANSITIONS`.

    Args:
        current: Source state.
        target: Desired state.

    Returns:
        True only for listed edges (unknown sources and same-state
        pairs are False; see module docstring for the intentional
        asymmetry with `assert_transition`).
    """
    return target in VALID_TRANSITIONS.get(current, set())


def assert_transition(current: ContradictionStatus, target: ContradictionStatus) -> None:
    """Validate a transition, allowing same-state as an idempotent no-op.

    Args:
        current: Source state.
        target: Desired state.

    Raises:
        InvalidTransitionError: If the pair is not a listed transition
            and not a same-state no-op (message names `current.value`
            and `target.value`).
    """
    if current == target:
        return  # idempotent no-op
    if not can_transition(current, target):
        raise InvalidTransitionError(
            f"Invalid contradiction transition: {current.value} -> {target.value}"
        )


def transition(current: ContradictionStatus, target: ContradictionStatus) -> ContradictionStatus:
    """Validate `current -> target` (via `assert_transition`) and return `target`.

    Propagates `InvalidTransitionError` from `assert_transition` for
    invalid pairs (same-state pairs are the idempotent no-op there).

    Args:
        current: Source state.
        target: Desired state.

    Returns:
        `target`, once validated.
    """
    assert_transition(current, target)
    return target


def reopen(current: ContradictionStatus) -> ContradictionStatus:
    """Reopen a CONFIRMADA contradiction (-> PENDENTE).

    Args:
        current: Current state.

    Returns:
        `ContradictionStatus.PENDENTE` iff `current` is CONFIRMADA.

    Raises:
        InvalidTransitionError: For every other source state (there is
            no reopen path out of terminal or pendente states).
    """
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
