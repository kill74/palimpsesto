# Guia de Anotação (Benchmark PT-PT)

- **Não inventar dados.** Todos os pares/perguntas são sintéticos **ou** reais; marca `synthetic`.
- **PT-PT.** Idioma europeu.
- **2º anotador** valida uma amostra; regista **concordância** (kappa/agreement).
- **Temporal:** `as_of`, `valid_from`, `valid_to`, `gold_evidence` (version+section).
- Tipos §12: `point_in_time`, `change`, `contradiction`, `no_evidence`, `multi_doc`.
- `gold_answer`, `gold_label`, `gold_contradiction`. **Rótulo vazio = não contar.**
- `contradiction_gold.yaml` ≥40 pares. Benchmark §12 10–20 docs + 100–200 perguntas.
- Seeds fixas; nunca afinar no test.
