# Changelog

Todas as mudanças notáveis. Keep a Changelog; reconstruído do histórico git; **nada inventado**; ver `docs/hardening/REPORT.md`. Versões reais (`__version__=0.1.4`, dynamic version; dist editable re-resolve após install).

## [0.1.4] — 2026-12-04 (não pronto para produção)
- WP1 + fixups + WP2 + WP-docs.

## [Unreleased]
### Added (documentation-only WP-docs)
- Full senior-level docs site (`mkdocs`, strict, PT-PT); ADR index; generated `reference/configuration.md` + `docs/openapi.json` + `MODULE_MAP.md`; diagrams (C4/ERD/sequence/state); `FINDINGS.md`/`QUESTIONS.md`; docs tooling (`check_docs_only`,`gen_*`); CI `docs` job; ruff D + pydoclint + interrogate 100%; **no behavior change**.
### WP1/WP2 (código; ver REPORT §9/§10)
- auth (`none|api_key|oidc`, OIDC/JWKS, RBAC), tenant 3-layer + RLS fail-closed + `rls_bypass` + `migrator`/`app`, `require_rls`, Python3.12/3.13, fastapi pin, B110, `SELECT 1`, migration `003`+`004`.
- CORS allowlist prod; rate-limiting; `pip-audit --skip-editable`.

## v0.1.3
- release baseline (see git tag/REPORT).

## v0.1.2
- optional API-key. (then WP1...)

## v0.1.0
- initial temporal knowledge base.
