# Perguntas abertas (maintainer)

> Documentação-only; nada decidido aqui muda código. Ver `docs/hardening/FINDINGS.md`. 

1. `PATCH /contradictions/{id}` (editor) vs **`POST /contradictions/{id}/review` (admin)** registado no meu WP1 — qual é o contrato pretendido? (código real: `PATCH`, editor + `DELETE` admin.)
2. `VersionStatus.revogada` — deve haver transição/endpoint explícito? `revogada→vigente` reactivação? (código: nunca produzido.)
3. `contradiction_status` `resolve_if_inactive` semântica + `reviewed_by/at`. 
4. `nli_score` calibração? `nli_status` prod? 
5. `known_at` (tempo de conhecimento) — planeado? 
6. Alinhamento N↔M? 
7. `eval_runs`... global vs tenant? 
8. `alignment_mode` prod? 
9. `auth_mode=none` +... humano §4 secrets/IdP. 
10. `PALIMPSESTO_REQUIRE_RLS` prod + role não-superuser + restauro-RLS (humano). 
11. `RateLimit` shared store + auth endpoint... no `/login`? 
12. `PATCH...400 vs 409`. 

Docstrings English; docs PT-PT? (brief flag.) `check-return-types=false` + `arg-type-hints-in-docstring=false`. 
