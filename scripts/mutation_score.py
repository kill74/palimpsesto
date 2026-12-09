"""Mutation-score ratchet for a cosmic-ray session.

Reads the session SQLite database produced by `cosmic-ray exec` and computes
`killed / (killed + survived)`. No score is invented: an empty session is an
error, never 100%.

Usage:
    python scripts/mutation_score.py .mutation.sqlite --floor 55
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


def score(path: Path) -> tuple[int, int, float]:
    """Return (killed, survived, percentage) for a cosmic-ray session.

    Args:
        path: Session SQLite database.

    Returns:
        Killed count, survived count and the percentage killed.

    Raises:
        ValueError: If the session has no recorded results.
    """
    if not path.exists():
        raise ValueError(f"no mutation session at {path}")
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT test_outcome, count(*) FROM work_results GROUP BY test_outcome"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ValueError(f"invalid mutation session {path}: {exc}") from exc
    finally:
        connection.close()
    killed = sum(count for outcome, count in rows if "KILLED" in str(outcome))
    survived = sum(count for outcome, count in rows if "SURVIVED" in str(outcome))
    total = killed + survived
    if total == 0:
        raise ValueError(f"no mutation results in {path}")
    return killed, survived, round(100 * killed / total, 2)


def main() -> None:
    """CLI entry point: exit 1 when the score is below the floor."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--floor", type=float, default=55.0, help="minimum score (%%)")
    args = parser.parse_args()
    killed, survived, percentage = score(args.session)
    print(f"killed {killed} · survived {survived} · score {percentage}% (floor {args.floor}%)")
    sys.exit(0 if percentage >= args.floor else 1)


if __name__ == "__main__":
    main()
