# Contribuir (docs + código)

## Branching & commits
- Uma fase = um branch = commits pequenos. `docs:`, `chore(docs):`, `ci(docs):`, `feat:`, `fix:`, `test:`. 
- **Nada pushed; PR só com aprovação do maintainer.** 
- **Documentation-only PRs:** prova AST (`scripts/check_docs_only.py`); só `src/`/`tests/`/`alembic/` são verificados; tooling/docs não conta como mudança de comportamento; **bugs → `docs/hardening/FINDINGS.md`, não corrigir no commit docs.**

## Gate
`make lint` · `mypy --strict src/` · `make test` · `make test-integration`(app) · `bandit -r src/ -ll` · `pip-audit --skip-editable` · `make docs-check`. **Sem `|| true`/`# noqa`/`# type: ignore`/`# nosec` sem justificação.** **Sem números inventados.** PT-PT docs / inglês código. 
