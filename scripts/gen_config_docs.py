#!/usr/bin/env python3
"""Generate `docs/reference/configuration.md` from the settings model.

Emits a table: env var (`PALIMPSESTO_*`), type, default, description
(from `Field(description=...)`), production rule. Re-runnable; output
committed; CI fails on drift. Source of truth: `palimpsesto.config`.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "reference" / "configuration.md"


def _type_str(annotation: object) -> str:
    """Readable type string for a Pydantic field annotation."""
    name = getattr(annotation, "__name__", None)
    if name:
        return name
    return str(annotation).replace("typing.", "").replace("NoneType", "None")


def main() -> None:
    """Build the configuration reference table. Returns nothing."""
    from palimpsesto.config import Settings

    prefix = Settings.model_config.get("env_prefix", "PALIMPSESTO_")
    fields = Settings.model_fields

    lines = [
        "# Referência de configuração (gerada)",
        "",
        "> Gerado por `scripts/gen_config_docs.py` a partir de `palimpsesto.config.Settings`. "
        "**Não editar à mão.** Prefixo de env: `" + str(prefix) + "`.",
        "> Valores por omissão mostrados como `(requerido)` quando não há default.",
        "",
        "| variável | tipo | default | descrição |",
        "|---|---|---|---|",
    ]
    for name, field in sorted(fields.items()):
        env = f"{prefix}{name.upper()}"
        typ = _type_str(field.annotation)
        if field.is_required():
            default = "(requerido)"
        else:
            default = f"`{field.default!r}`"
            if getattr(field, "default_factory", None) is not None:
                default = "(fábrica)"
        desc = (field.description or "").replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{env}` | `{typ}` | {default} | {desc} |")

    lines.append("")
    lines.append(
        "**Regra produção:** `PALIMPSESTO_ENVIRONMENT=production` → `fail_fast_if_insecure_production` "
        "(auth `none` recusado; `api_key` exige chave; `oidc` exige issuer/audience/JWKS; `alg=none` nunca; "
        "CORS `*` recusado; `PALIMPSESTO_REQUIRE_RLS` recomendado `true`; role BD não-superuser). "
        "Fonte: `palimpsesto.config` + `palimpsesto.api.auth`."
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(fields)} settings)")


if __name__ == "__main__":
    main()
