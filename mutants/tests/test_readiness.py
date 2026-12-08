"""Tests for the readiness gate runner (package 7)."""

from __future__ import annotations

from pathlib import Path

import yaml
from scripts.readiness import (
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
                    {
                        "id": "bad",
                        "kind": "automated",
                        "command": "python3 -c 'raise SystemExit(1)'",
                    },
                    {
                        "id": "refusal",
                        "kind": "automated",
                        "command": "python3 -c 'raise SystemExit(2)'",
                        "expect": "nonzero",
                    },
                    {
                        "id": "human",
                        "kind": "human",
                        "command": None,
                        "inputs_needed": "40 annotations",
                    },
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
    assert human["status"] == "NOT_VERIFIED" and human["inputs_needed"] == "40 annotations"


def test_summarize_and_table(tmp_path: Path) -> None:
    results = [run_gate(g) for g in load_gates(_gates(tmp_path))]
    counts = summarize(results)
    assert counts == {"PASS": 2, "FAIL": 1, "NOT_VERIFIED": 1}
    table = render_table(results)
    assert "**NOT_VERIFIED**" in table and "| human |" in table


def test_write_status_writes_generated_document(tmp_path: Path) -> None:
    target = tmp_path / "PRODUCTION_READINESS.md"
    document = "# Title\n\nGenerated only.\n"
    write_status(target, document)
    assert target.read_text(encoding="utf-8") == document


def test_record_roundtrip_never_assumes_pass(tmp_path: Path) -> None:
    from scripts.readiness import declared_results, load_record

    assert all(r["status"] == "NOT_VERIFIED" for r in declared_results())
    assert load_record(tmp_path / "missing.yaml") == declared_results()


def test_real_gates_yaml_has_no_unknown_kind() -> None:
    """Every committed gate is automated/automated_env/human/external with an owner."""
    gates = load_gates()
    kinds = {g.get("kind") for g in gates}
    assert kinds <= {"automated", "automated_env", "human", "external"}
    for gate in gates:
        assert gate.get("owner") in {"agent", "human", "external", "environment"}, gate["id"]
        if gate.get("command") is None:
            assert gate.get("inputs_needed"), f"{gate['id']} has no command and no inputs_needed"
            assert gate.get("verify_command"), f"{gate['id']} has no verify_command"
            assert gate.get("runbook"), f"{gate['id']} has no runbook"
