# Limitações conhecidas (Fase 2 — Diff semântico)

## `alignment_mode`

`/diff` devolve `alignment_mode="semantic"|"positional"`. Sem embeddings
(`NULL`/sem `bge-m3`/Ollama) → **posicional**; CLI avisa; `similarity=null`.

## Sumário só conteúdo

Secções de metadados (`Versão N`, título, `autor`, `data`...) são
`is_metadata`, **não** alinhadas nem contadas no `N section(s) changed`.
Configurável (`treat_title_version_as_metadata`, `metadata_section_patterns`).

## Alinhamento de secções 1↔1 (não N↔M)

O alinhamento usa `scipy.optimize.linear_sum_assignment`, que produz um
emparelhamento **um-para-um** entre secções antigas e novas.

- **Divisão (1→N / split):** uma secção antiga que se torna duas novas não é
  registada como "dividida". A secção antiga emparelha com a mais similar;
  o excedente novo fica como `adicionada`.
- **Fusão (N→1 / merge):** duas secções antigas fundidas numa nova não são
  registadas como "fundida". Uma emparelha; a outra fica como `removida`.
- **Chunking da Fase 1:** uma secção grande partida em vários chunks é
  **reconstruída** por `section` + `position` antes de alinhar. Mas se a
  nova versão renomeia/divide a secção, vê os pontos acima.

**Não implementado:** tipo `dividida`/`fundida` nem deteção N↔M.
Proposta opcional para Fase 2.5.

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
