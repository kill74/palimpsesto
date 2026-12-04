# Contradições e NLI

> Fonte: `contradictions/`, `llm/nli*.py`, `api/routes/contradictions.py`, testes. **`nli_score` NÃO é probabilidade calibrada.**

## NLI (`NLIClassifier` Protocol)

`predict(premise,hypothesis) -> NLIResult(label, score, nli_status)`, `predict_batch`. Backends: `OllamaNLIClassifier`, `TransformersNLIClassifier`, `FakeNLI`, `build_nli_classifier` (`PALIMPSESTO_NLI_BACKEND=transformers|ollama|fake`). **`nli_status: ok|unavailable`**; `unavailable`=NLI indisponível → fallback `nli_score=0.0`, nunca levanta, nunca converte em "não contradição". `nli_score`∈[0,1] clamped mas não calibrado. **Bounded cache** (`_CACHE_MAXSIZE`, FIFO evict; `ContradictionResultCache`). `aggregate_labels`, `split_sentences`, `normalize_label`. **Simétrico** contradição (`_symmetric_nli`, cache order-insensitive). 

## Pipeline contradições

`ContradictionService` + `find_candidates` + `_symmetric_nli` + detection + `tenant_id`; tenant-scoped raw `COALESCE`+RLS. `contradiction_threshold`. 

## Estado `ContradictionStatus`

`candidata` → `pendente` → `confirmada` | `rejeitada` | `descartada` → `resolvida`. `PATCH /contradictions/{id}` (editor) **valida transição state-machine** (`ContradictionStatus(update.status)`, 400 invalid; 404). `DELETE` admin. (Ver `docs/architecture/state-machines.md`.) **`nli_score` não prova contradição;** `no_evidence`/... 

## `no_evidence`

Recuperação sem evidência suficiente → `no_evidence` / recusa a adivinhar (não inventa). `nli_status=unavailable` distinto.

---
*Source of truth: `contradictions/service.py`, `llm/nli.py`, `llm/nli_transformers.py`, `api/routes/contradictions.py`, `ContradictionStatus`.*
