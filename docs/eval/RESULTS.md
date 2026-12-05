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
| Conjunto | n | Proveniência | Comando |
|---|---|---|---|
| `questions.draft.yaml` | 150 (141 answerable, 9 `no_evidence`) | 14 documentos reais Wikipédia PT, dump sha256 em `data/manifest.yaml`, seed 42 | `python3 -m scripts.data.build_questions --root . --target 150 --seed 42` |

Não há métricas de accuracy: gold é verdadeiro **por construção** (span reconstruído do texto armazenado). Naturalidade PT-PT por verificar por humano antes de `questions.yaml`.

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
