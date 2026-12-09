"""Generate docs/HUMAN_TODO.md from gates.yaml + the recorded gate statuses.

Only gates that are not PASS are listed. Every entry has the exact input
needed, the one command that verifies it, its runbook and the expected
evidence. Nothing is claimed verified.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # make `scripts.*` importable when run as a file
    sys.path.insert(0, str(ROOT))

from scripts.readiness import (  # noqa: E402 - after the sys.path bootstrap
    ai_side_complete,
    load_record,
    summarize,
    verdict,
)

OUT = ROOT / "docs/HUMAN_TODO.md"

TITLES = {
    "b8_annotations": "Anotar 40 pares de contradições (desbloqueia o B8)",
    "second_reviewer": "Segundo revisor humano para concordância (κ)",
    "question_review": "Rever as 150 perguntas construídas",
    "licences": "Confirmar licenças (docs/QUESTIONS.md Q13–Q17)",
    "oidc_idp": "IdP OIDC real (issuer/audience/JWKS + credenciais)",
    "prod_db_role": "Role de BD de produção não-superuser + REQUIRE_RLS",
    "tls_domain": "TLS, domínio e reverse proxy/ingress",
    "prod_restore": "Drill de restauro em staging/produção + RPO/RTO",
    "sharepoint": "Credenciais SharePoint/Graph + confirmar delta-sync",
    "gdpr": "Decisões GDPR/DPIA, retenção e anonimização",
}
PRIORITY = list(TITLES)
OWNER_LABEL = {
    "human": "Humano",
    "external": "Externo (credenciais/infra)",
    "environment": "Ambiente (ferramenta indisponível aqui)",
}


def _order(gate: dict[str, Any]) -> tuple[int, int]:
    owner_rank = {"human": 0, "external": 1, "environment": 2}.get(str(gate.get("owner")), 3)
    gate_id = str(gate["id"])
    return (owner_rank, PRIORITY.index(gate_id) if gate_id in PRIORITY else len(PRIORITY))


def main() -> None:
    """Render the human todo page (PT-PT) and print its path."""
    results = [r for r in load_record() if r["status"] != "PASS"]
    counts = summarize(results)
    ai_state = "todos PASS" if ai_side_complete(results) else "por resolver"
    lines = [
        "# O que falta ao humano (gerado)",
        "",
        "> Gerado por `scripts/gen_human_todo.py` a partir de `gates.yaml` + "
        "`docs/hardening/gate_status.yaml`. **Não editar à mão.**",
        f"> Veredicto: **{verdict(results)}**. Gates agent-owned: **{ai_state}**. "
        "B8 / Fase 4 continua HUMAN-BLOCKED (0/40 `human_verified`).",
        f"> Gates não verificados: {len(results)} "
        f"(PASS {counts['PASS']} · FAIL {counts['FAIL']} · NOT_VERIFIED {counts['NOT_VERIFIED']}).",
        "",
    ]
    current_owner = None
    for index, gate in enumerate(sorted(results, key=_order), start=1):
        owner = str(gate.get("owner", "human"))
        if owner != current_owner:
            lines += [f"## {OWNER_LABEL.get(owner, owner)}", ""]
            current_owner = owner
        title = TITLES.get(str(gate["id"]), str(gate["id"]))
        lines += [
            f"### {index}. {title} (`{gate['id']}`)",
            f"- **Precisas de:** {gate.get('inputs_needed') or 'ver gates.yaml'}",
            f"- **Verificar com:** `{gate.get('verify_command') or '(sem comando)'}`",
            f"- **Runbook:** `{gate.get('runbook') or 'docs/HUMAN_TODO.md'}`",
            f"- **Evidência esperada:** {gate.get('expected_evidence') or 'ver runbook'}",
            "",
        ]
    lines += [
        "## Comandos de estado",
        "",
        "```bash",
        "make readiness      # corre os gates e regenera esta página",
        "make human-todo     # regenera esta página a partir do último registo",
        "python scripts/readiness.py --list   # todos os gates",
        "```",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT} not_verified={len(results)}")


if __name__ == "__main__":
    main()
