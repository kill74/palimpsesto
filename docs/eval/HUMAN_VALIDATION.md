# Validação humana da amostra silver (passo mínimo)

> **Estado atual: `0/40` itens `human_verified`. B8 / Fase 4 continua HUMAN-BLOCKED.**
> Este documento descreve o passo humano; **nada aqui foi executado pelo agente**.

## O que fazer
1. Gerar a amostra cega (o rótulo silver fica escondido; inclui itens `needs_human`):
   ```bash
   make annotate-sample N=40
   ```
   Saída: `data/silver/annotate_sample.draft.yaml` (semente registada: 42).
2. Rever cada par com o CLI existente (modo cego recomendado):
   ```bash
   make annotate-contradictions ANNOTATOR=<o-seu-id-humano> PROFILE=reviewer1 ARGS="--blind"
   ```
   Teclas: `c` contradiction · `e` entailment · `n` neutral · `s` skip · `u` undo · `q` sair.
3. Exportar as revisões humanas para `benchmark/data/contradiction_gold.yaml`:
   ```bash
   make annotate-contradictions ANNOTATOR=<o-seu-id-humano> PROFILE=reviewer1 ARGS="--export"
   ```
   Só depois de existirem revisões reais é que o ficheiro é escrito; com `0` revisões o CLI recusa.

## O que isso desbloqueia
- **Concordância humano–silver** (acordo bruto, κ, por classe) = estimativa da exatidão do rótulo silver.
- Cada item revisto por humano conta para **B8** pelos seus próprios méritos (`human_verified`).
- Com **≥ 40** itens `human_verified`, `make eval-contradictions` deixa de recusar certificar B8.

## Esforço esperado (ESTIMATIVA, não medição)
- ~30 s por item ⇒ 40 itens ≈ **20 minutos** (estimativa grosseira; varia com o revisor).
- Um segundo revisor (colega/orientador) na mesma amostra permite κ entre humanos.

## Regras
- Um LLM **nunca** é anotador humano. Nunca escrever `human_verified` sem revisor e data reais.
- Não alterar `contradiction_gold.yaml` / `questions.yaml` por meios automáticos.
- B8 só muda com revisão humana real; o silver **não** conta para B8.

## Verificação (um comando)
```bash
make human-progress   # n/40, balance de classes e próximo comando
make kappa            # Cohen's κ (dois perfis humanos; recusa ids llm:*)
```
`human-progress` só dá `PASS` com ≥40 pares `human_verified` no gold.
