"""Version-status lifecycle transitions (PALIMPSESTO.md §6).

Ingestion drives the automatic edges (``ingest/pipeline.py``):
``agendada`` (future ``valid_from``), ``vigente`` (in force now) and
``substituida`` (replaced by a successor, or its validity already
ended). This module owns the one operator-driven edge set:

- ``revoke``: ``agendada``/``vigente`` -> ``revogada``. Revocation is
  a *status-only* operator withdrawal: retrieval already excludes
  ``revogada`` rows unconditionally (see ``retrieval/temporal.py``),
  so neither ``valid_to`` nor the knowledge interval are touched --
  which is what makes reactivation lossless. Ending validity at a
  date is not revocation; that is ``valid_to``/``substituida``.
- ``reactivate``: ``revogada`` -> whichever status
  :func:`derive_version_status` computes from the version's dates
  (``agendada``/``vigente``/``substituida``).

``substituida`` is terminal for operators: a superseded version's
history is already closed, and withdrawing it would rewrite answers
for dates before its successor. Revoking an already-``revogada``
version is an idempotent no-op (mirrors
``contradictions/states.py``), so replayed requests are safe.
"""

from datetime import date

from palimpsesto.db.models import VersionStatus

# Operator-revocable source states: ``substituida`` is terminal (see
# the module docstring) and ``revogada`` is the idempotent no-op case.
REVOKE_ALLOWED_FROM: frozenset[VersionStatus] = frozenset(
    {VersionStatus.AGENDADA, VersionStatus.VIGENTE}
)


class InvalidVersionTransitionError(Exception):
    """Raised when a version status transition is not allowed."""


def derive_version_status(valid_from: date, valid_to: date | None, today: date) -> VersionStatus:
    """Compute the ingestion-derived status for a set of validity dates.

    This is the single derivation the pipeline's automatic status
    assignment and operator reactivation both use, so a reactivated
    version lands on exactly the status ingestion would have given it.

    Args:
        valid_from: First valid day (inclusive).
        valid_to: End of validity (exclusive), or None for open-ended.
        today: Reference business date.

    Returns:
        ``AGENDADA`` when ``valid_from`` is in the future;
        ``SUBSTITUIDA`` when ``valid_to`` has been reached; otherwise
        ``VIGENTE``.
    """
    if valid_from > today:
        return VersionStatus.AGENDADA
    if valid_to is not None and today >= valid_to:
        return VersionStatus.SUBSTITUIDA
    return VersionStatus.VIGENTE


def revoke_status(current: VersionStatus) -> VersionStatus:
    """Return the status after revoking a version in ``current``.

    Args:
        current: The version's current status.

    Returns:
        ``REVOGADA`` (including the idempotent already-revoked case).

    Raises:
        InvalidVersionTransitionError: When ``current`` is
            ``SUBSTITUIDA`` -- a superseded version cannot be revoked.
    """
    if current == VersionStatus.REVOGADA:
        return VersionStatus.REVOGADA  # idempotent no-op
    if current not in REVOKE_ALLOWED_FROM:
        raise InvalidVersionTransitionError(
            f"Invalid version transition: {current.value} -> {VersionStatus.REVOGADA.value}"
        )
    return VersionStatus.REVOGADA


def reactivate_status(
    current: VersionStatus, valid_from: date, valid_to: date | None, today: date
) -> VersionStatus:
    """Return the status after reactivating a version in ``current``.

    Args:
        current: The version's current status; must be ``REVOGADA``.
        valid_from: First valid day (inclusive).
        valid_to: End of validity (exclusive), or None for open-ended.
        today: Reference business date.

    Returns:
        The ingestion-derived status (see :func:`derive_version_status`).

    Raises:
        InvalidVersionTransitionError: When ``current`` is not
            ``REVOGADA`` -- only a revoked version can be reactivated.
    """
    if current != VersionStatus.REVOGADA:
        raise InvalidVersionTransitionError(
            f"Invalid version transition: {current.value} -> reactivated"
        )
    return derive_version_status(valid_from, valid_to, today)


__all__ = [
    "REVOKE_ALLOWED_FROM",
    "InvalidVersionTransitionError",
    "derive_version_status",
    "reactivate_status",
    "revoke_status",
]
