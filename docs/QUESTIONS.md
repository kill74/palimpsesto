# Perguntas abertas (maintainer)

> Documentação-only; nada decidido aqui muda código. Ver `docs/hardening/FINDINGS.md`. 

1. `PATCH /contradictions/{id}` (editor) vs **`POST /contradictions/{id}/review` (admin)** registado no meu WP1 — qual é o contrato pretendido? (código real: `PATCH`, editor + `DELETE` admin.)
2. `VersionStatus.revogada` — deve haver transição/endpoint explícito? `revogada→vigente` reactivação? **Resolvido:** transição explícita implementada (`POST .../revoke|reactivate`, editor; só-estado; reativação para o estado derivado pelas datas) — ver CHANGELOG [Unreleased].
3. `contradiction_status` `resolve_if_inactive` semântica + `reviewed_by/at`. 
4. `nli_score` calibração? `nli_status` prod? 
5. `known_at` (tempo de conhecimento) — planeado? 
6. Alinhamento N↔M? 
7. `eval_runs`... global vs tenant? **Resolvido:** tenant-scoped desde a migração `013` (RLS incluída; export/erase por tenant cobrem eval_runs). 
8. `alignment_mode` prod? 
9. `auth_mode=none` +... humano §4 secrets/IdP. 
10. `PALIMPSESTO_REQUIRE_RLS` prod + role não-superuser + restauro-RLS (humano). 
11. `RateLimit` shared store + auth endpoint... no `/login`? 
12. `PATCH...400 vs 409`. 
13. **DRE**: `robots.txt` em `diariodarepublica.pt` devolve SPA HTML sem diretivas; não há aviso de reutilização verificável. Confirmar termos/licença com o maintainer antes de usar como fonte (DA0: decisão **não usar**).
14. **ASSIN / ASSIN 2** (`nilc-nlp`): licença `unknown` no cartão HF e vazia no script original. Confirmar autorização de redistribuição/uso com os autores/NILC; enquanto isso **não usar** como validação externa.
15. **PORTULAN / MNLI-PT**: localizar conjunto com licença explícita e confirmar que é tradução automática antes de qualquer uso.
16. O brief referencia `PALIMPSESTO_LIMITATIONS_CLOSURE.md` e uma especificação «§12» como ficheiros do repo; **não existem**. Fonte real das regras de anotação: `benchmark/annotation_guidelines.md` (Fase 4 §12: 10–20 docs, 100–200 perguntas, perguntas escritas por humano, 2.º anotador). Confirmar se o maintainer pretende adicionar esses documentos ao repo.
17. **EUR-Lex**: após os primeiros pedidos válidos, passou a devolver **AWS WAF challenge** (202 + `challenge.js`). Não contornámos. Se o maintainer conseguir acesso autorizado (cookie/API oficial), o fetcher `eurlex.py` pode ser reativado; while blocked, a fonte real é a Wikipédia PT (dumps).

Docstrings English; docs PT-PT? (brief flag.) `check-return-types=false` + `arg-type-hints-in-docstring=false`. 
