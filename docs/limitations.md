# Limitações conhecidas (Fase 2 — Diff semântico)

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

**Não implementado na Fase 2:** tipo `dividida`/`fundida` nem deteção N↔M.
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

`NLIClassifier` é assíncrono. Backend default `OllamaNLI`. Sem LLM NLI
configurado/em baixo, `predict` devolve `neutral` (conservador) — nunca
crasha. Pares com **números/datas/negação diferentes** são `alterada_no_
significado` por regex **sem** depender de NLI. Backend incerto →
`alterada_no_significado` (não esconder mudanças).

## Resumo

Só `alterada_no_significado`. Se qualquer número/data do `summary` não
existir literalmente num dos excertos, o resumo é **descartado** e devolvem-
se só os excertos. Sem Ollama / JSON inválido → só excertos.
