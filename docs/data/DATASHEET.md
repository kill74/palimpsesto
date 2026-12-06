# Datasheet — corpus, candidatos e benchmark (DA6)

> **2026-12-05.** Todos os números abaixo vieram de comandos executados; nenhum é estimado.
> Ver `docs/hardening/REPORT.md` §§12–17 para comandos e saídas.

## 1. Para que serve / para que **não** serve
- **Serve:** corpus real PT-PT versionado para exercitar ingestão, versionamento, `valid_from`, `content_hash` e tenancy; miner independente de mudanças; benchmark **construído** de QA temporal; candidatos de contradição para revisão humana; calibração-proxy externa (quando houver dataset licenciado).
- **Não serve** para afirmar precisão/acurácia de B8/Fase 4: **0/40 itens `human_verified`**. Nada aqui é gold verificado.

## 2. Fontes, licenças e decisões (`docs/data/SOURCES.md`)
| Fonte | Uso | Licença | Decisão |
|---|---|---|---|
| Wikipédia PT (dump `pages-meta-history4`, 2026-12-02) | corpus + revisões | CC BY-SA 4.0 (atribuição; partilha por igual) | **USAR** (só dumps; API proibida por robots) |
| EUR-Lex | — | CC BY 4.0 / CC0, mas WAF | **NÃO USAR** neste ambiente (Q17) |
| DRE | — | termos não verificáveis (SPA) | **NÃO USAR** (Q13) |
| ASSIN / ASSIN 2 | — | `unknown` | **NÃO USAR** (Q14); rótulos não medem contradição |
| PORTULAN / MNLI-PT | — | não verificada, tradução automática | **NÃO USAR** (Q15) |

## 3. Seleção e amostragem
- **Corpus:** 1 930 candidatos elegíveis do dump (ns=0, ≥2 revisões substantivas, filtro PT-BR, sem biografias/entretenimento); amostragem estratificada com **seed 42** (institucional / estatística / taxonomia), 15 selecionados → **14 documentos**, **90 versões**, **1 excluído por PII** (`docs/data/EXCLUDED.md`).
- **Regras de revisão substantiva:** descartar `revert`/vandalismo por resumo; descartar mudança < 2% sem resumo; máx. 10 revisões/artigo.
- **Candidatos (DA2):** pares adjacentes + não-adjacentes → pool 533 → amostra estratificada **seed 42**, **160 itens** (`data/candidates/contradictions.draft.yaml`). Estratos: numeric 36, entity 23, rewording 32, unrelated 20, addition 18, cosmetic 17, deletion 9, negation 4, date 1. ~64 itens de mudança semântica. Controlos negativos `unrelated` vêm de frases de secções/documentos diferentes.
- **Benchmark construído (DA3):** 256 gerados → **150 itens** (`data/benchmark/questions.draft.yaml`), seed 42: `value_at` 88, `changed_between` 45, `no_evidence` 9, `first_version_with` 8. 141 answerable / 9 unanswerable; 14 documentos.

## 4. Proveniência, PII e armazenamento
- `data/manifest.yaml`: 9 campos obrigatórios (source, url, revision_id, retrieved_at, licence, attribution, sha256, language_variant, pii_scan) + `dump_sha256`. Validador falha em campo ausente / hash inválido / variante não PT-PT / PII não limpo.
- PII: e-mails, telefones, NIF com **validação de checksum**, IBAN. 1 documento excluído; nenhum texto com PII ingerido.
- Conteúdo em `data/` (**gitignored**); repo committa só scripts, manifesto (metadados), seeds e fixtures sintéticas. CC BY-SA **não** é redistribuído no repo.

## 5. Vieses conhecidos
- **Domínio:** taxonomia, estatística olímpica/eleitoral e instituições — **não** legislacao consolidada (EUR-Lex bloqueado). Resultados não generalizeiam para texto legal.
- **Variante:** filtro PT-BR heurístico; artigos sobre temas estrangeiros escritos em pt.wikipedia podem conter marcas BRCA; sem revisão humana da variante.
- **Miner:** seleção por `difflib` + regras; controlos `unrelated` não provam contradição; poucos `date_change`/`modality_change` na amostra real.
- **Benchmark construído:** gold é verdadeiro por construção, mas perguntas **não** foram escritas/revistas por humano (§12) — naturalidade PT-PT por verificar.
- **Externo:** nenhum dataset humano licenciado usado; ASSIN não mede contradição e é domain-mismatch.

## 5b. Silver standard (LLM-anotado) — NOT B8
- **Anotador:** `qwen2.5:7b@845dbda0ea48` (GPU AMD ROCm), 2 prompts (`PA_direct`, `PB_guidelines`) × 3 amostras self-consistency, temp 0.2, seed 42, política **strict**. **Não** é independente por modelo (um só LLM local); vieses partilhados possíveis. Anotador ≠ modelo NLI em teste.
- **Controlos de verdade conhecida (SYNTHETIC-CONTROL):** PA 0.7559 · PB 0.8346 · limiar pré-commitado 0.75 · n=127 → passou.
- **Cobertura:** 160 itens → 54 `llm_silver` (33.75%), 106 `needs_human` (66.25%). **0 contradições silver** (todas entailment) → recall de contradição não mensurável.
- **Ficheiros:** `data/silver/contradictions.silver.yaml`, `data/silver/annotator_manifest.json`, `data/silver/annotate_sample.draft.yaml` (40 cegos para revisão humana).
- **Nunca** `human_verified`: 0 revisões humanas feitas.

## 6. Estado dos gates
- **B8 / Fase 4: HUMAN-BLOCKED — 0/40 `human_verified`.** Candidatos: 160 (`auto_proposed`); silver: 54 `llm_silver` + 106 `needs_human`; benchmark: 150 (`constructed`); externo: ausente.

## 7. Wording permitido / proibido
- **Permitido:** «Evaluated on an LLM-annotated silver-standard set (n=54, strict agreement policy, controls passed) and on a constructed temporal benchmark (n=150); human validation of a random sample is pending.»
- **Proibido (sem contexto de honestidade):** «human-verified», «manually verified», «gold standard», «B8 complete», «calibrated» (sem `proxy`), «inter-annotator agreement» para números LLM–LLM. O teste `tests/test_forbidden_wording.py` aplica isto em CI.
