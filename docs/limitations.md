# Limitações conhecidas (Fase 2 — Diff semântico)

## `alignment_mode`

`/diff` devolve `alignment_mode="semantic"|"positional"`. Sem embeddings
(`NULL`/sem `bge-m3`/Ollama) → **posicional**; CLI avisa; `similarity=null`.

## Sumário só conteúdo

Secções de metadados (`Versão N`, título, `autor`, `data`...) são
`is_metadata`, **não** alinhadas nem contadas no `N section(s) changed`.
Configurável (`treat_title_version_as_metadata`, `metadata_section_patterns`).

## Alinhamento de secções N↔M e rename (atualizado)

O emparelhamento base continua a ser **1↔1** (`linear_sum_assignment`), mas cada resultado passa a ser **anotado** (`match_kind`/`group_id`):

- **Rename:** par alinhado com títulos diferentes e similaridade ≥ 0.8 → `match_kind="rename"`.
- **Split (1→N):** secção nova não emparelhada contida numa secção antiga alinhada → `match_kind="split"` + `group_id` (status continua `added`).
- **Merge (N→1):** secção antiga não emparelhada contida numa nova alinhada → `match_kind="merge"` + `group_id` (status continua `removed`).
- A **classificação de mudanças** continua 1↔1 (os metadados N↔M não fundem mudanças).

## Tempo de conhecimento (`known_at`) — ADR 0002

`document_versions` tem `known_from`/`known_to` (tempo de conhecimento `[known_from, known_to)`, `known_to NULL` = crença atual). A consulta aceita `known_as_of` (UTC, não futuro) em `/search` e `/ask`; por omissão é "agora" e reproduz o comportamento `as_of` anterior.

**Limitações:** `valid_to` ainda é fechado in-place ao substituir; para `known_at` no passado usa-se reconstrução (`known_to > T ⇒ valid_to tratado como aberto`), exata para fechos automáticos mas não para `valid_to` explícito depois substituído. Gestão de `known_at` para `diff`/candidatos de contradição não está exposta.

## Reconstrução de secções

Secções reconstruídas de chunks guardados. `section=None` (chunking fixo)
trata cada chunk como secção. Embedding da secção = **média** dos embeddings
dos seus chunks (chunks `NULL` ignorados). Sem nenhum embedding numa secção,
a similaridade cosseno não pode ser calculada; cai para **alinhamento puramente
posicional** (não se inventam embeddings).

## Embeddings

Reutilizados, **não** recalculados no diff. Pré-condição: a ingestão grava
`chunks.embedding`. Correção mínima à Fase 1 incluída. Sem modelo de
embeddings no Ollama (ou serviço em baixo), embeddings ficam `NULL` e o
alinhamento recorre a posição.

## NLI

`NLIClassifier` é assíncrono. Backends configuráveis (`nli_backend`):
**`transformers`** (default; `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`,
multilingue, **CPU**, extra opcional `pip install .[nli]`), `ollama`, `fake`.
**NUNCA `neutral` silencioso quando indisponível:** `nli_status="unavailable"`
+ `nli_available=false`. **Diff:** sem NLI e sem decisão regex →
`alterada_no_significado`. **Contradições (F3): NLI indisponível = erro
explícito, nunca 0.** Pares com números/datas/negação diferentes →
`alterada_no_significado` por regex **sem** NLI. Números em palavra PT
(`um/primeiro/1º→1`) normalizados; `úteis⇄corridos` distinção. Backend
incerto → `alterada_no_significado`. Benchmark `make eval-nli`
(transformers vs Ollama, acordo+tempo; qualidade medida, não garantida).

## Resumo

Só `alterada_no_significado`. Se qualquer número/data do `summary` não
existir literalmente num dos excertos, o resumo é **descartado** e devolvem-
se só os excertos. Sem Ollama / JSON inválido → só excertos.
