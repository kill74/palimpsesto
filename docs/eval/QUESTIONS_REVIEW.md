# Revisão humana das perguntas construídas (gate `question_review`)

> 149/150 perguntas foram sinalizadas pela revisão LLM (ambíguas/fuga de resposta).
> As sugestões estão em `data/silver/questions.review.yaml` e **não** foram aplicadas.

## O que fazer
1. Abrir `data/benchmark/questions.draft.yaml` e `data/silver/questions.review.yaml`.
2. Para cada item, criar `data/benchmark/questions.review.yaml`:
   ```yaml
   decisions:
     q-0037: {decision: accept, reviewer: ana}
     q-0038: {decision: reject, reviewer: ana, reason: "ambígua"}
     q-0039: {decision: edit, reviewer: ana, changes: {text: "Pergunta corrigida?"}}
   ```
3. Construir `questions.yaml` (só itens revistos):
   ```bash
   make build-questions-yaml
   ```

## Regras
- O gold da resposta **não** se altera à mão: é lido mecanicamente da versão guardada.
- Os itens ficam `human_reviewed`, nunca `human_verified`.
- Sem decisão para todos os itens, o comando recusa (`NOT_VERIFIED`) e lista os que faltam.
