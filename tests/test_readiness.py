"""Tests for the readiness gate runner (package 7)."""

from __future__ import annotations

from pathlib import Path

import yaml
from scripts.readiness import (
    STATUS_SECTION,
    load_gates,
    render_table,
    run_gate,
    summarize,
    write_status,
)


def _gates(tmp_path: Path) -> Path:
    path = tmp_path / "gates.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "gates": [
                    {"id": "ok", "kind": "automated", "command": "python3 -c 'pass'"},
                    {"id": "bad", "kind": "automated", "command": "python3 -c 'raise SystemExit(1)'"},
                    {"id": "refusal", "kind": "automated", "command": "python3 -c 'raise SystemExit(2)'", "expect": "nonzero"},
                    {"id": "human", "kind": "human", "command": None, "needed_input": "40 annotations"},
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_run_gate_statuses(tmp_path: Path) -> None:
    gates = {g["id"]: g for g in load_gates(_gates(tmp_path))}
    assert run_gate(gates["ok"])["status"] == "PASS"
    assert run_gate(gates["bad"])["status"] == "FAIL"
    assert run_gate(gates["refusal"])["status"] == "PASS"  # deliberate refusal
    human = run_gate(gates["human"])
    assert human["status"] == "NOT_VERIFIED" and human["needed_input"] == "40 annotations"


def test_summarize_and_table(tmp_path: Path) -> None:
    results = [run_gate(g) for g in load_gates(_gates(tmp_path))]
    counts = summarize(results)
    assert counts == {"PASS": 2, "FAIL": 1, "NOT_VERIFIED": 1}
    table = render_table(results)
    assert "**NOT_VERIFIED**" in table and "| human |" in table


def test_write_status_is_idempotent(tmp_path: Path) -> None:
    target = tmp_path / "PRODUCTION_READINESS.md"
    target.write_text("# Title\n\nHand-written intro.\n", encoding="utf-8")
    table = "| gate | status | kind | detail |\n|---|---|---|---|\n| ok | **PASS** | automated | |"
    counts = {"PASS": 1, "FAIL": 0, "NOT_VERIFIED": 0}
    write_status(target, table, counts)
    first = target.read_text(encoding="utf-8")
    write_status(target, table, counts)
    assert target.read_text(encoding="utf-8") == first
    assert "Hand-written intro." in first
    assert first.count(STATUS_SECTION) == 1


def test_real_gates_yaml_has_no_unknown_kind() -> None:
    """Every committed gate is automated/automated_env/human/external."""
    gates = load_gates()
    kinds = {g.get("kind") for g in gates}
    assert kinds <= {"automated", "automated_env", "human", "external"}
    for gate in gates:
        if gate.get("command") is None:
            assert gate.get("needed_input"), f"{gate['id']} has no command and no needed_input"
