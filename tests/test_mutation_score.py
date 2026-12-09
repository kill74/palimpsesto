"""Tests for the mutation-score ratchet (real counts, never estimated)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from scripts.mutation_score import score


def _session(path: Path, outcomes: list[str]) -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE work_results (job_id text, test_outcome text)")
    connection.executemany(
        "INSERT INTO work_results VALUES (?, ?)", [(str(i), o) for i, o in enumerate(outcomes)]
    )
    connection.commit()
    connection.close()


def test_score_counts_killed_and_survived(tmp_path: Path) -> None:
    session = tmp_path / "session.sqlite"
    _session(session, ["TestOutcome.KILLED"] * 3 + ["TestOutcome.SURVIVED"])
    assert score(session) == (3, 1, 75.0)


def test_empty_session_is_an_error(tmp_path: Path) -> None:
    session = tmp_path / "empty.sqlite"
    _session(session, [])
    with pytest.raises(ValueError, match="no mutation results"):
        score(session)


def test_missing_session_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no mutation session"):
        score(tmp_path / "absent.sqlite")


def test_invalid_session_is_an_error(tmp_path: Path) -> None:
    session = tmp_path / "empty.sqlite"
    sqlite3.connect(session).close()
    with pytest.raises(ValueError, match="invalid mutation session"):
        score(session)
