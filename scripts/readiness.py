"""Gate-by-gate readiness runner (package 7).

Reads `gates.yaml` and runs each gate's command for real. A gate with no
runnable command is **NOT_VERIFIED** and must state the exact input needed;
nothing is assumed verified. Exit code is non-zero if any runnable gate fails,
or (with `--require-all`) if any gate is not verified.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
GATES = ROOT / "gates.yaml"
STATUS_SECTION = "## Gate status (generated)"


def load_gates(path: Path = GATES) -> list[dict[str, Any]]:
    """Load gate definitions from YAML."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    gates = data.get("gates", [])
    if not gates:
        raise ValueError(f"no gates in {path}")
    return [dict(g) for g in gates]


def run_gate(gate: dict[str, Any]) -> dict[str, Any]:
    """Run one gate; return id/status/output (no fabricated pass)."""
    gate_id = str(gate["id"])
    command = gate.get("command")
    if not command:
        return {
            "id": gate_id,
            "status": "NOT_VERIFIED",
            "kind": gate.get("kind", "unknown"),
            "needed_input": gate.get("needed_input", ""),
            "output": "",
        }
    env = {**os.environ, **{str(k): str(v) for k, v in (gate.get("env") or {}).items()}}
    result = subprocess.run(  # noqa: S602 - commands come from the committed gates.yaml
        command, shell=True, cwd=ROOT, capture_output=True, text=True, env=env, check=False
    )  # noqa: S603
    expect = gate.get("expect", "zero")
    ok = (result.returncode == 0) if expect == "zero" else (result.returncode != 0)
    return {
        "id": gate_id,
        "status": "PASS" if ok else "FAIL",
        "kind": gate.get("kind", "automated"),
        "returncode": result.returncode,
        "expect": expect,
        "output": (result.stdout or result.stderr or "").strip()[-2000:],
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, int]:
    """Count statuses."""
    counts = {"PASS": 0, "FAIL": 0, "NOT_VERIFIED": 0}
    for result in results:
        counts[str(result["status"])] += 1
    return counts


def render_table(results: list[dict[str, Any]]) -> str:
    """Markdown table of gate statuses."""
    lines = ["| gate | status | kind | detail |", "|---|---|---|---|"]
    for result in results:
        detail = result.get("needed_input") or result.get("output", "").splitlines()[-1:] or ""
        detail = (detail[0] if isinstance(detail, list) and detail else detail)
        detail = str(detail).replace("|", "\\|")[:120]
        lines.append(f"| {result['id']} | **{result['status']}** | {result.get('kind', '')} | {detail} |")
    return "\n".join(lines)


def write_status(
    path: Path, table: str, counts: dict[str, int], intro: str = ""
) -> None:
    """Replace the generated section in a readiness page (idempotent)."""
    text = path.read_text(encoding="utf-8") if path.exists() else "# Production readiness\n"
    head = text.split(STATUS_SECTION)[0].rstrip()
    block = (
        f"{STATUS_SECTION}\n\n"
        f"{intro}"
        "> Gerado por `scripts/readiness.py --write`. Não editar à mão.\n\n"
        f"Contagens: PASS {counts['PASS']} · FAIL {counts['FAIL']} · NOT_VERIFIED {counts['NOT_VERIFIED']}.\n\n"
        f"{table}\n"
    )
    path.write_text(head + "\n\n" + block, encoding="utf-8")


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", action="append", help="Run only these gate ids (repeatable)")
    parser.add_argument("--list", action="store_true", help="List gates")
    parser.add_argument("--write", action="store_true", help="Write the status section to PRODUCTION_READINESS.md")
    parser.add_argument("--require-all", action="store_true", help="Fail if any gate is not verified")
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    gates = load_gates()
    if args.list:
        print("\n".join(f"{g['id']:22} {g.get('kind', ''):12} {g.get('command') or '(no command)'}" for g in gates))
        return
    selected = [g for g in gates if not args.gate or g["id"] in set(args.gate)]
    results = [run_gate(g) for g in selected]
    counts = summarize(results)
    table = render_table(results)
    if args.write:
        write_status(ROOT / "PRODUCTION_READINESS.md", table, counts)
        write_status(
            ROOT / "docs/PRODUCTION_READINESS.md",
            table,
            counts,
            intro=(
                "> Estado de prontidão calculado a partir de gates reais; "
                "a fonte de verdade é `docs/hardening/READINESS_MATRIX.yaml`.\n"
                "> **NOT PRODUCTION READY** enquanto os gates humanos/externos não tiverem evidência.\n\n"
            ),
        )
    if args.json:
        print(json.dumps({"counts": counts, "results": results}, ensure_ascii=False, indent=1))
    else:
        print(table)
        print(f"\nPASS {counts['PASS']} · FAIL {counts['FAIL']} · NOT_VERIFIED {counts['NOT_VERIFIED']}")
    failed = counts["FAIL"] > 0
    not_verified = counts["NOT_VERIFIED"] > 0
    sys.exit(1 if failed or (args.require_all and not_verified) else 0)


if __name__ == "__main__":
    main()
