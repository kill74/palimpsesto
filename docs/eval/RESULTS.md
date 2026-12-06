# Resultados de avaliação (provenância explícita)

> **2026-12-05.** Cada run regista o seu git SHA (`git rev-parse HEAD`) e o hash do dataset;
> o SHA do commit final é o da última linha de `docs/hardening/REPORT.md`.
> Nenhum número é inventado; cada secção diz de onde veio o dado e por que está vazia, se estiver.

## A. B8 — `human_verified` (o único que conta)
| Métrica | Valor |
|---|---|
| Itens `human_verified` | **0 / 40 exigidos** |
| `make eval-contradictions` | `blocked: true` — "contradiction_gold has 0 pairs; need >= 40. NOT inventing data." |

Comando real: `python3 benchmark/eval_contradictions.py benchmark/data/contradiction_gold.yaml`.
**Veredito: HUMAN-BLOCKED.** Para desbloquear: `make annotate-contradictions ANNOTATOR=<id> ARGS=--export` até ≥40 revisões reais.

## B. Construído — `constructed` (NOT B8 — exploratory)

> Banner: **CONSTRUCTED — NOT B8**. Gold é verdadeiro **por construção** (span reconstruído do texto armazenado). Não é B8 nem revisto por humano.

**Corpus:** 14 documentos / 84 versões reais (Wikipédia PT) no tenant `benchmark`; `questions.draft.yaml` n=150 (141 answerable, 9 `no_evidence`), seed 42, hash `a1b4da23…`.

**Avaliação exploratória de retrieval em `as_of`** (query = pergunta gerada; configuração BM25-only `--alpha 0 --min-score 0` porque o modelo anotador ocupava a memória e o `bge-m3` não estava disponível em simultâneo):

| Métrica | Valor [IC 95% bootstrap] | n |
|---|---|---|
| `answer_in_context` (answerable, exclui `first_version_with` cujo gold é um revision id) | **0.9248** [0.8797, 0.9624] | 133 |
| `value_at` answer-in-context | 0.9318 [0.875, 0.9773] | 88 |
| `changed_between` answer-in-context | 0.9111 [0.8222, 0.9778] | 45 |
| `first_version_with` version-recall | 0.875 [0.625, 1.0] | 8 |
| `no_evidence` correct-absence | 1.0 [1.0, 1.0] | 9 |

Comando: `PALIMPSESTO_DATABASE_URL=… python -m scripts.eval.eval_constructed --root . --alpha 0 --min-score 0 --persist` · git SHA `4f534a5` · persistido em `eval_runs`.
Ressalvas: métricas de retrieval, não de resposta; `no_evidence` = 9 e recuperação devolveu resultados em todos (ausência não trivial, mas n pequeno); `first_version_with` n=8. Naturalidade PT-PT por verificar por humano antes de `questions.yaml`.

## B2. Silver (LLM-annotated) — NOT B8, NOT gold

> Banner: **SILVER (LLM-annotated) — NOT B8**. Anotadores são LLMs, nunca humanos; ids `llm:<model>@<digest>:<prompt>`.

**Run real:** modelo `qwen2.5:7b@845dbda0ea48` (100% GPU, AMD ROCm), 2 configurações de prompt (`PA_direct`, `PB_guidelines`) × 3 amostras self-consistency, temperatura 0.2, seed 42, política **strict**. Manifesto: `data/silver/annotator_manifest.json`.
- **Independência de modelo: NÃO** (um só modelo local; difere por prompt + amostras). Risco residual: vieses partilhados entre anotadores e com o sistema.
- **Circularidade:** anotador ≠ modelo NLI em teste (`mDeBERTa-v3-base-mnli-xnli`) → sem sobreposição.
- **Controlos de verdade conhecida (SYNTHETIC-CONTROL):** acurácia por anotador `PA_direct=0.7559`, `PB_guidelines=0.8346` (limiar pré-commitado **0.75**, n=127) → gate passou.

| Cobertura | n | % |
|---|---|---|
| `llm_silver` (strict) | 54 | 33.75% |
| `needs_human` | 106 | 66.25% |

**Achado honesto importante:** **0 itens silver com rótulo `contradiction`** (todos `entailment`); o 7B não deteta a mudança numérica em parágrafos longos e ruidosos, e 66% ficam `needs_human` (muitas vezes porque uma configuração devolveu `unclear` por falha da citação exata). Consequência: **o recall de contradição não é mensurável neste silver**.

**Avaliação do sistema no silver (NLI real `transformers`, split dev/test determinístico, limiar só em dev):**
| Métrica | Valor |
|---|---|
| n silver | 54 (dev 27 / test 27) |
| limiar (dev) | 0.05 · dev_f1 0.0 |
| P / R / F1 (contradiction) | **null / null / null** (sem positivos gold) |
| Confusão (test) | TP 0 · FP 0 · FN 0 · **TN 27** |
| Abstain | 0.0 |
| `threshold_source` / `calibrated` | `silver_proxy` / **`proxy`** (nunca `true`) |

Comando: `PALIMPSESTO_NLI_BACKEND=transformers python -m scripts.eval.silver.eval_silver --root . --nli real --persist` · git SHA `1d3e1fd` · persistido em `eval_runs`.
**Validação humana: 0/40 feita.** Amostra cega de 40 preparada em `data/silver/annotate_sample.draft.yaml` (ver `docs/eval/HUMAN_VALIDATION.md`).

## C. Validação externa — `external_human_dataset` (NOT B8 — domain/label mismatch)
| Conjunto | n | Situação |
|---|---|---|
| ASSIN / ASSIN 2 | 0 usados | `license: unknown` → recusados (`docs/QUESTIONS.md` Q14). Mesmo com licença, rótulos `NONE/ENTAILMENT/PARAPHRASE` **não medem contradição**. |
| PORTULAN / MNLI-PT | 0 usados | licença/variante não verificadas (Q15). |

Comando executado com **stand-in SINTÉTICO** (não é validação externa): `make eval-external-nli` → banner **«EXTERNAL VALIDATION — NOT B8 — domain/label mismatch»**, n_test=3, n_dev=1, abstain=0.0, `threshold_source=external_proxy`, `calibrated=proxy`, dataset sha256 `ba2483ab…`, persistido em `eval_runs` (id=1, git_sha `a721fde`). Bootstrap 95% CI e matriz de confusão impressos; a classe `contradiction` tem n=0.

## Regras aplicadas
- Só `human_verified` conta para B8; `constructed` / `external_human_dataset` / `auto_proposed` são reportados à parte.
- Nenhuma afinação em test: limiar externo vem de DEV; `calibrated=proxy`, nunca `calibrated=true`.
- Toda a tabela futura deve incluir: proveniência, n, CI 95%, hash do dataset, git SHA e comando.
