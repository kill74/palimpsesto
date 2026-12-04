# Achados (documentation-only; NÃO corrigidos aqui)

> Brief §0: bugs/smells/contradições → registar, não corrigir em commit docs. Ver `docs/QUESTIONS.md`. Nada inventado.

## Contradições docs-vs-código encontradas NESTE WP
1. **`PATCH /contradictions/{id}` (editor) + `DELETE /contradictions/{id}` (admin), NÃO `POST /contradictions/{id}/review` (admin).** Route real `api/routes/contradictions.py` + `rbac.ENDPOINT_ROLES`. O meu WP1 README/ADR registou `POST /contradictions/{id}/review`. **Docs reais corrigidos;** `docs/QUESTIONS.md`. (Código não tocado.) 
2. **Contradiction invalid transition → 409**, não 400; 400 só `ContradictionStatus(...)` nome inválido. `contradictions/states.py` `assert_transition`. 
3. **`version_status=revogada` existe mas NENHUM código o produz** (nem endpoint). `_update_version_status` só agendada/vigente/substituida; `_close_previous`→substituida. 
4. `PATCH /contradictions` error... `reviewed_by`,`reviewed_at`. 

## Comportamento observado a documentar honestamente
5. `nli_score` clamped [0,1] mas **não calibrado**; `nli_status=unavailable`≠não-contradição; `no_evidence`. `NLIError`. 
6. `_close_previous_version` `try/except return` + `continue`; `_close_previous_versions` `noqa: BLE001` (pré-existente); embeddings falham→null; contradiction NLI não quebra. 
7. `is_valid_at` `[valid_from, valid_to)`. `_update_version_status` `today>=valid_to→substituida`, `valid_from>today→agendada`. 
8. `alignment_mode=semantic|positional`; 1↔1; **N↔M not implemented.** `known_at` not implemented. 
9. `eval_runs` global (sem tenant). 
10. `app.tenant_id` app-managed scope (não fronteira contra app comprometida); bypass não-GUC `rls_bypass`. 

## Pré-existentes no código (não introduzidos por este WP; logados, não corrigidos)
11. **`# type: ignore` ×3** justificados (scipy `import-untyped`, `arg-type`, `assignment`); **`# noqa`** (`BLE001`, `E402`, `method-assign` em... pre-existentes); `try/except` `noqa: BLE001`. Nada novo adicionado por este WP-docs. 
12. `docs/index.html` (Sphinx antigo) → conflito mkdocs `index.md`; `exclude_docs`. 
13. `mkdocs-material` EOL notice (não-erro). 
14. `check-return-types=false` + `check-style-mismatch=false` pydoclint (conflito DOC203 + `arg-type-hints-in-docstring=false`); `allow_init_docstring=true` + `allowInitDocstring`; **D107 ruff vs DOC301**. 
15. `pip-audit` editable `palipsesto 0.1.0` dist vs `__version__ 0.1.3`; `--skip-editable`. 
16. histórico WP1-fixups/WP2: asyncpg cross-loop; `app.tenant_id=''`; `SET ROLE` persistente; PG16 `GRANT SET ON PARAMETER` custom-GUC não restringe; superuser-RLS-inert; `test_ingest_command`; `Palimpsesto`→`Palimpsesto`... `palimpsesto`; segfault asyncpg py3.15; `test_default_settings`. ver `REPORT`. 
17. `Palimpsesto` NOT production ready. 
