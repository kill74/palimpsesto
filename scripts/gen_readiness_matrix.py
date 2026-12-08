"""Generate READINESS_MATRIX.md from READINESS_MATRIX.yaml (single source)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs/hardening/READINESS_MATRIX.yaml"
OUT = ROOT / "docs/hardening/READINESS_MATRIX.md"
STATUSES = ("DONE", "PARTIAL", "NOT_STARTED", "HUMAN_BLOCKED", "EXTERNAL")
OWNERS = ("agent", "human", "external", "environment")


def main() -> None:
    """Render the Markdown matrix and print status counts (no invented rows)."""
    data = yaml.safe_load(SRC.read_text(encoding="utf-8"))
    rows = data["rows"]
    counts = Counter(str(r["status"]) for r in rows)
    owners = Counter(str(r.get("owner", "unknown")) for r in rows)
    lines = [
        "# Readiness matrix (STEP A)",
        "",
        "> Gerado de `READINESS_MATRIX.yaml` por `scripts/gen_readiness_matrix.py`. "
        "**Não editar à mão.** Status: DONE · PARTIAL · NOT_STARTED · HUMAN_BLOCKED · EXTERNAL. "
        "Owner: agent · human · external · environment.",
        "> **B8 / Fase 4: HUMAN-BLOCKED.** Silver é LLM-anotado, nunca gold nem human-verified.",
        "",
        "## Briefs disponíveis",
        "",
    ]
    for name, state in data.get("briefs_available", {}).items():
        lines.append(f"- **{name}:** {state}")
    lines += ["", "## Contagem por estado", "", "| estado | n |", "|---|---|"]
    for status in STATUSES:
        lines.append(f"| {status} | {counts.get(status, 0)} |")
    lines += ["", "## Contagem por owner", "", "| owner | n |", "|---|---|"]
    for owner in OWNERS:
        lines.append(f"| {owner} | {owners.get(owner, 0)} |")
    lines += [
        "",
        f"**Total: {len(rows)} linhas.**",
        "",
        "## Matriz",
        "",
        "| brief | id | item | owner | estado | evidência | blocker / input |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        item = str(r.get("item", "")).replace("|", "\\|")
        ev = str(r.get("evidence", "") or "—").replace("|", "\\|")
        need = str(r.get("needed_input", "") or "—").replace("|", "\\|")
        owner = str(r.get("owner", "unknown"))
        lines.append(
            f"| {r['brief']} | {r['id']} | {item} | {owner} | **{r['status']}** | {ev} | {need} |"
        )
    lines.append("")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT} rows={len(rows)} counts={dict(counts)} owners={dict(owners)}")


if __name__ == "__main__":
    main()
