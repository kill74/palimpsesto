# Relatório — Palimpsesto (esqueleto; NÃO preenchido com resultados inventados)

> **Estado honesto:** estrutura pronta. **Não** afirmamos resultados de avaliação reais.
> `make eval` / `make eval-contradictions` **bloqueiam** sem dados anotados.
> **Não production.** `synthetic` marcado. 

## 1. Resumo
Palimpsesto = base de conhecimento com **memória temporal** (bitemporal): `as_of` + `ingested_at` (`known_at` **NÃO** implementado; ver README),
diff semântico, contradições, substituição. Fases 1–3 implementadas; Fase 4 `run_eval.py` pronto.

## 2. RQs (§3)
- **RQ1.** Filtragem temporal estruturada melhora exatidão vs RAG sem versões? → **baselines B0–B3**; **PENDENTE `make eval`.** 
- **RQ2.** Combinação candidatos+NLI deteta melhor contradições em PT-PT? → **`eval_contradictions` nli_only/rules_only/hybrid + modelos**; **PENDENTE `contradiction_gold.yaml`≥40**; smoke sintético separado. 
- **RQ3.** Sinais preveem substituição? → `find_supersedes_candidates`; **PENDENTE benchmark.** 

## 3. Método / protocolo §13
Baselines B0/B1/B2/B3; métricas temporal_precision, accuracy, recall@k, F1 contradições, correct_refusal, latency p50/p95;
**3 seeds [42,43,44] mean±sd + bootstrap 95%**; `make eval`. Ablações; error analysis. 

## 4. Resultados
**(vazio — não inventado.)** Correr `make eval`, `make eval-diff`, `make eval-contradictions`, `make eval-nli` com dados anotados.

## 5. Limitações (ver docs/limitations.md)
1↔1 split/merge; regex vs semântica; NLI não garantido; `nli_status`; embeddings NULL→posicional; metadados; grounding numérico; dataset pequeno. 

## 6. Reprodutibilidade
`make up`, `make eval`, seeds fixas, configs versionadas, `eval_runs`, `git_sha`. 

*(2–4 págs; conclusões frágeis com CI; não inventar dados.)*
