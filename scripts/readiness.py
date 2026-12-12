"""Gate-by-gate readiness runner (package 7).

Reads `gates.yaml` and runs each gate's command for real. A gate with no
runnable command is **NOT_VERIFIED** and must state the exact input needed;
nothing is assumed verified. Exit code is non-zero if any runnable gate fails,
or (with `--require-all`) if any gate is not verified.

`--record` persists the observed statuses to `docs/hardening/gate_status.yaml`
(bound to the git tree hash); `--write` regenerates the readiness pages from
that record without re-running anything, so documentation drift can be checked
in CI without a database.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
GATES = ROOT / "gates.yaml"
STATUS_FILE = ROOT / "docs/hardening/gate_status.yaml"
STATUS_SECTION = "## Gate status (generated)"
VERDICT_READY = "PRODUCTION READY"
VERDICT_NOT_READY = "NOT PRODUCTION READY"


def load_gates(path: Path = GATES) -> list[dict[str, Any]]:
    """Load gate definitions from YAML."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    gates = data.get("gates", [])
    if not gates:
        raise ValueError(f"no gates in {path}")
    return [dict(g) for g in gates]


def gate_inputs(gate: dict[str, Any]) -> str:
    """Exact input needed by a gate (new key, legacy fallback)."""
    return str(gate.get("inputs_needed") or gate.get("needed_input") or "")


def tree_hash() -> str:
    """Git tree hash of HEAD (merge-agnostic evidence binding)."""
    result = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def run_gate(gate: dict[str, Any]) -> dict[str, Any]:
    """Run one gate; return id/status/output (no fabricated pass)."""
    gate_id = str(gate["id"])
    command = gate.get("command")
    base = {
        "id": gate_id,
        "kind": gate.get("kind", "unknown"),
        "owner": gate.get("owner", "unknown"),
        "inputs_needed": gate_inputs(gate),
        "verify_command": str(gate.get("verify_command") or ""),
        "runbook": str(gate.get("runbook") or ""),
        "expected_evidence": str(gate.get("expected_evidence") or ""),
    }
    if not command:
        return {**base, "status": "NOT_VERIFIED", "output": ""}
    env = {**os.environ, **{str(k): str(v) for k, v in (gate.get("env") or {}).items()}}
    result = subprocess.run(  # noqa: S602 - commands come from the committed gates.yaml
        command, shell=True, cwd=ROOT, capture_output=True, text=True, env=env, check=False
    )  # noqa: S603
    expect = gate.get("expect", "zero")
    ok = (result.returncode == 0) if expect == "zero" else (result.returncode != 0)
    wanted = gate.get("expect_output_contains")
    if wanted:
        combined = (result.stdout or "") + (result.stderr or "")
        # A nonzero exit alone is not a refusal: any crash (import
        # error, bad path) would otherwise PASS an expect:nonzero gate.
        ok = ok and str(wanted) in combined
    return {
        **base,
        "status": "PASS" if ok else "FAIL",
        "command": command,
        "returncode": result.returncode,
        "expect": expect,
        "output": (result.stdout or result.stderr or "").strip()[-2000:],
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, int]:
    """Count statuses."""
    counts = {"PASS": 0, "FAIL": 0, "NOT_VERIFIED": 0}
    for result in results:
        # A tampered/unknown recorded status must not crash --write.
        counts[str(result["status"])] = counts.get(str(result["status"]), 0) + 1
    return counts


def verdict(results: list[dict[str, Any]]) -> str:
    """Production verdict: ready only when every gate is PASS."""
    return VERDICT_READY if all(r["status"] == "PASS" for r in results) else VERDICT_NOT_READY


def ai_side_complete(results: list[dict[str, Any]]) -> bool:
    """True when every agent-owned gate is PASS (human/external may remain)."""
    agent = [r for r in results if r.get("owner") == "agent"]
    return all(r["status"] == "PASS" for r in agent)


def render_table(results: list[dict[str, Any]]) -> str:
    """Markdown table of gate statuses with owner and needed input."""
    lines = ["| gate | status | owner | needed input / detail |", "|---|---|---|---|"]
    for result in results:
        detail = result.get("inputs_needed") or result.get("output", "").splitlines()[-1:] or ""
        detail = detail[0] if isinstance(detail, list) and detail else detail
        detail = str(detail).replace("|", "\\|")[:140]
        lines.append(
            f"| {result['id']} | **{result['status']}** | {result.get('owner', '')} | {detail} |"
        )
    return "\n".join(lines)


def _detail(result: dict[str, Any]) -> str:
    """Short human-readable detail for a gate result."""
    if result.get("inputs_needed"):
        return str(result["inputs_needed"])
    lines = str(result.get("output", "")).strip().splitlines()
    return lines[-1] if lines else ""


def save_record(results: list[dict[str, Any]], path: Path = STATUS_FILE) -> None:
    """Persist observed gate statuses bound to the tree hash.

    Merges into any existing record instead of replacing it: running a
    subset (``--gate lint --record``) must never erase the other gates'
    statuses and shrink the verdict to whatever subset ran. Gates with
    no recorded row yet are written as NOT_VERIFIED so a newly declared
    gate can never be invisible in the generated pages.
    """
    merged: dict[str, dict[str, Any]] = {}
    if path.exists():
        existing = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for row in existing.get("gates", []):
            merged[str(row.get("id"))] = {
                "id": str(row.get("id")),
                "status": str(row.get("status")),
                "owner": str(row.get("owner", "")),
                "detail": str(row.get("detail") or ""),
            }
    for r in results:
        merged[str(r["id"])] = {
            "id": str(r["id"]),
            "status": str(r["status"]),
            "owner": str(r.get("owner", "")),
            "detail": _detail(r),
        }
    declared = {g["id"]: g for g in load_gates()}
    final: list[dict[str, Any]] = []
    for gate_id, gate in declared.items():
        row = merged.get(gate_id)
        if row is None:
            row = {
                "id": gate_id,
                "status": "NOT_VERIFIED",
                "owner": str(gate.get("owner", "unknown")),
                "detail": gate_inputs(gate),
            }
        final.append(row)
    record = {
        "version": 1,
        "tree_hash": tree_hash(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "counts": summarize(final),
        "gates": final,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(record, allow_unicode=True, sort_keys=False), encoding="utf-8")


def declared_results() -> list[dict[str, Any]]:
    """Every gate as NOT_VERIFIED (used when no record exists; never assumes PASS)."""
    return [
        {
            "id": g["id"],
            "status": "NOT_VERIFIED",
            "owner": g.get("owner", "unknown"),
            "kind": g.get("kind", "unknown"),
            "inputs_needed": gate_inputs(g),
            "verify_command": str(g.get("verify_command") or ""),
            "runbook": str(g.get("runbook") or ""),
            "expected_evidence": str(g.get("expected_evidence") or ""),
            "output": "",
        }
        for g in load_gates()
    ]


def load_record(path: Path = STATUS_FILE) -> list[dict[str, Any]]:
    """Load recorded statuses UNION declared gates.

    Every gate in ``gates.yaml`` appears exactly once, in declaration
    order: recorded rows overlay the NOT_VERIFIED defaults, and a gate
    declared after the record was written still shows up (as
    NOT_VERIFIED) instead of vanishing from the verdict and pages.
    """
    declared = declared_results()
    if not path.exists():
        return declared
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    recorded = {str(row.get("id")): row for row in data.get("gates", [])}
    results = []
    for base in declared:
        row = recorded.get(str(base["id"]))
        if row is None:
            results.append(base)
            continue
        recorded_status = str(row.get("status"))
        results.append(
            {
                **base,
                # A tampered/unknown recorded status is a FAIL, never a
                # silent pass (or a KeyError crash in summarize).
                "status": recorded_status
                if recorded_status in {"PASS", "FAIL", "NOT_VERIFIED"}
                else "FAIL",
                "owner": str(row.get("owner") or base.get("owner", "")),
                "output": str(row.get("detail") or ""),
            }
        )
    return results


def _render_document(results: list[dict[str, Any]], counts: dict[str, int], intro: str) -> str:
    agent = [r for r in results if r.get("owner") == "agent"]
    agent_pass = sum(1 for r in agent if r["status"] == "PASS")
    return (
        "# Production Readiness & Engineering Hardening\n\n"
        f"**Verdict (generated): `{verdict(results)}`.**\n\n"
        "> Gerado por `scripts/readiness.py --write`. Não editar à mão.\n"
        f"{intro}"
        f"> Gates agent-owned: **{agent_pass}/{len(agent)} PASS** (o backlog restante está na matriz). "
        "B8 / Fase 4 continua HUMAN-BLOCKED (0/40 human_verified).\n\n"
        f"Contagens: PASS {counts['PASS']} · FAIL {counts['FAIL']} · "
        f"NOT_VERIFIED {counts['NOT_VERIFIED']}.\n\n"
        f"{render_table(results)}\n\n"
        "## Human / external work\n\n"
        "See [`docs/HUMAN_TODO.md`](HUMAN_TODO.md) (generated from `gates.yaml`).\n"
    )


def write_status(path: Path, document: str) -> None:
    """Write a fully generated readiness document (no hand-written parts)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")


def write_pages(results: list[dict[str, Any]]) -> None:
    """Regenerate both readiness pages from gate declarations + record."""
    counts = summarize(results)
    write_status(
        ROOT / "PRODUCTION_READINESS.md",
        "# Production Readiness\n\n"
        f"> Gerado por `scripts/readiness.py --write`. Não editar à mão.\n"
        f"> Veredicto: **{verdict(results)}**. Tabela completa e trabalho humano: "
        "`docs/PRODUCTION_READINESS.md` e `docs/HUMAN_TODO.md`.\n",
    )
    write_status(
        ROOT / "docs/PRODUCTION_READINESS.md",
        _render_document(
            results,
            counts,
            intro=(
                "> A fonte de verdade é `gates.yaml` + `docs/hardening/READINESS_MATRIX.yaml` "
                "+ `docs/limitations.yaml`.\n"
            ),
        ),
    )


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", action="append", help="Run only these gate ids (repeatable)")
    parser.add_argument("--list", action="store_true", help="List gates")
    parser.add_argument("--record", action="store_true", help="Run gates and save their status")
    parser.add_argument(
        "--write", action="store_true", help="Regenerate readiness pages from the record"
    )
    parser.add_argument(
        "--require-all", action="store_true", help="Fail if any gate is not verified"
    )
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    gates = load_gates()
    if args.list:
        print(
            "\n".join(
                f"{g['id']:22} {g.get('kind', ''):12} {g.get('owner', ''):10} "
                f"{g.get('command') or g.get('verify_command') or '(no command)'}"
                for g in gates
            )
        )
        return
    if args.gate or args.record or not args.write:
        selected = [g for g in gates if not args.gate or g["id"] in set(args.gate)]
        results = [run_gate(g) for g in selected]
        if args.record:
            save_record(results)
            results = load_record()  # render from the record so --write is idempotent
    else:
        results = load_record()
    counts = summarize(results)
    table = render_table(results)
    agent = [r for r in results if r.get("owner") == "agent"]
    agent_pass = sum(1 for r in agent if r["status"] == "PASS")
    if args.write:
        write_pages(results)
    if args.json:
        print(json.dumps({"counts": counts, "results": results}, ensure_ascii=False, indent=1))
    else:
        print(table)
        print(
            f"\nPASS {counts['PASS']} · FAIL {counts['FAIL']} · NOT_VERIFIED {counts['NOT_VERIFIED']}"
        )
        print(f"Verdict: {verdict(results)} · agent-owned gates {agent_pass}/{len(agent)} PASS")
    # A recorded FAIL fails every invocation mode -- including
    # `--write` page regeneration, which previously exited 0 and let
    # docs drift checks pass over a red record.
    failed = counts["FAIL"] > 0
    not_verified = counts["NOT_VERIFIED"] > 0
    sys.exit(1 if failed or (args.require_all and not_verified) else 0)


if __name__ == "__main__":
    main()
