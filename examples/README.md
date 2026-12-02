# Exemplo de Referência - Palimpsesto

Este diretório contém o conjunto sintético de documentos usado em testes, demos e no README.

## Documentos

| Documento | Versão | Vigência | Conteúdo relevante |
|---|---|---|---|
| Regulamento de Férias | v1 | 2023-01-01 → 2024-08-31 | 22 dias úteis |
| Regulamento de Férias | v2 | 2024-09-01 → 2025-08-31 | 25 dias úteis |
| Regulamento de Férias | v3 | 2025-09-01 → | 25 dias + 1 dia por cada 5 anos de antiguidade |
| Manual do Colaborador | v4 | 2024-01-01 → | Continua a indicar 22 dias |

## Ficheiros

- `ferias_v1.md` - Regulamento de Férias versão 1 (22 dias úteis)
- `ferias_v2.md` - Regulamento de Férias versão 2 (25 dias úteis)
- `ferias_v3.md` - Regulamento de Férias versão 3 (25 dias + 1 por 5 anos)
- `manual_colaborador_v4.md` - Manual do Colaborador versão 4 (22 dias úteis)

## Perguntas e Resultado Esperado

| Pergunta | Resultado esperado |
|---|---|
| Quantos dias de férias em março de 2025? | 25 (v2) |
| O que mudou da v1 para a v2? | aumento de 22 para 25 dias |
| Há contradições em vigor em março de 2025? | sim: Manual v4 (22) vs. Regulamento v2 (25) |
| Qual é a política de teletrabalho? | recusa: sem evidência (não existe neste conjunto) |

## Como Usar

```bash
# Ingerir os documentos
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01

# Fazer perguntas
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
palimpsesto ask "Qual é a política de teletrabalho?" --as-of 2025-03-01

# Comparar versões
palimpsesto diff "Regulamento de Férias" --from 1 --to 2
```

## Nota

Todos os documentos são sintéticos e criados para fins de demonstração e teste.
