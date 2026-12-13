# Métricas de confiança — o que está medido, o que não está

> Página honesta para leitura de piloto. Todos os números abaixo vêm de
> documentos já publicados no repositório
> ([`RESULTS.md`](RESULTS.md), [`../data/DATASHEET.md`](../data/DATASHEET.md));
> nenhum é novo nem estimado. O detalhe de cada execução — comando, SHA,
> hash do conjunto de dados e intervalo de confiança — está em
> [`RESULTS.md`](RESULTS.md). As limitações estruturais estão em
> [`../LIMITATIONS.md`](../LIMITATIONS.md).

## O que está medido

### Padrão silver anotado por LLM (não é validação humana)

- **54 itens** com rótulo silver de um total de **160** candidatos
  (54 `llm_silver` com política estrita de concordância; 106 ficam
  `needs_human`).
- Anotadores: um único modelo local (`qwen2.5:7b`), duas configurações de
  prompt (`PA_direct` e `PB_guidelines`) e três amostras de
  auto-consistência. Não há independência entre anotadores por modelo.
- Controlos de verdade conhecida (sintéticos), com limiar pré-definido de
  **0,75** e n=127: `PA_direct` = **0,7559** e `PB_guidelines` =
  **0,8346** — o limiar foi cumprido e o gate passou.
- Achado central, sem maquilhagem: **0 itens silver têm o rótulo
  `contradiction`** (todos são `entailment`). Por isso, neste silver, a
  precisão, a revocação e a F1 para contradições são **nulas por ausência
  de positivos** (não mensuráveis), e a calibração do limiar é apenas
  **proxy** (`calibrated=proxy` nos registos; ver `RESULTS.md` §B2).

### Benchmark construído de QA temporal (exploratório)

- **150 itens** construídos a partir de versões reais (141 respondíveis,
  9 sem evidência), com o texto verdadeiro lido mecanicamente das versões
  armazenadas. Não é B8 nem foi revisto por humanos.
- Métrica exploratória de recuperação (não de resposta final, configuração
  BM25-only registada em `RESULTS.md` §B): `answer_in_context` =
  **0,9248** [IC 95%: 0,8797–0,9624], n=133. Os desdobramentos por tipo de
  pergunta estão em `RESULTS.md`; note-se que `first_version_with` tem
  n=8 e `no_evidence` tem n=9 — amostras pequenas, a ler com cautela.

### Testes de software

A suite atual recolhe **1600+** testes. Testes verdes provam
comportamento de código (incluindo cobertura total da suite unitária,
exigida em CI); **não** provam acurácia de modelo nem qualidade de
anotação. São duas afirmações diferentes e não devem ser confundidas.

## O que NÃO está medido (ainda)

- **B8 (contradições verificadas por humanos): pendente — 0/40 verificados
  por humanos.** O comando que certifica B8 recusa fazê-lo com menos de 40
  itens verificados por humanos; sem essa revisão, não há precisão nem
  revocação de contradições em que se possa confiar.
- **Calibração: pendente.** Sem conjunto verificado por humanos, qualquer
  limiar é apenas um proxy de trabalho — pode mudar quando a revisão
  humana existir e não deve ser apresentado como calibração definitiva.
- **Perguntas do benchmark construído:** 150 itens gerados e verificados
  mecanicamente, mas **0 perguntas escritas ou revistas por humanos**; a
  naturalidade em PT-PT está por confirmar e o segundo anotador exigido
  pelo desenho da avaliação ainda não participou. Por isso
  `questions.yaml` ainda não foi escrito.
- **Validação externa:** nenhum conjunto de dados humano licenciado foi
  usado (ASSIN/ASSIN 2 foram recusados por licença não verificável e os
  seus rótulos não medem contradição; PORTULAN não foi verificado). A
  execução com um substituto sintético está identificado como tal e não
  conta como validação externa.
- **SharePoint/Graph ao vivo:** **NOT_VERIFIED** — não há tenant nem
  credenciais neste ambiente. O pré-voo `scripts/verify_sharepoint_live.py`
  prova o acesso real quando as variáveis do Graph estiverem presentes e,
  sem elas, conclui explicitamente `NOT_VERIFIED`.

## Como correr as avaliações

Alvos `make` documentados no README (o limiar escolhe-se sempre no
conjunto de desenvolvimento, nunca no de teste):

| Comando | Para que serve | Estado honesto |
|---|---|---|
| `make eval-contradictions` | Métricas de contradição por rótulo, com IC 95% por bootstrap | **Bloqueado**: exige ≥40 itens verificados por humanos (hoje 0/40) |
| `make eval-contradictions-silver` | Avaliação sobre o padrão silver (n=54/160) | Corre; resultados em `RESULTS.md` §B2 (NOT B8) |
| `make eval-constructed` | Recuperação no benchmark construído (n=150) | Corre; resultados exploratórios em `RESULTS.md` §B (NOT B8) |
| `make eval-diff` | Precisão/revocação/F1 de diff e alinhamento | Depende do conjunto `diff_gold.yaml` |
| `make eval-nli` | Comparação de backends NLI (acordo e tempos) | Medição de acordo, não de acurácia |
| `make annotate-contradictions` | Revisão humana dos candidatos (retomável, modo cego) | É o passo que desbloqueia o B8: `ANNOTATOR=<id>` até ≥40 revisões |

## Como ler estes números

- **Silver e construído não são B8.** São instrumentos de trabalho com
  proveniência explícita, úteis para comparar configurações — não são
  evidência de qualidade perante humanos.
- **Testes ≠ acurácia.** Cobertura de código a 100% e avaliações de modelo
  respondem a perguntas diferentes.
- O que falta é trabalho humano identificável: 40 revisões independentes
  de contradições, revisão das 150 perguntas construídas, segundo
  anotador e credenciais de um tenant Graph real. Até lá, a afirmação
  honesta é a do cabeçalho de [`../LIMITATIONS.md`](../LIMITATIONS.md):
  **não pronto para produção**.
