# GDPR / DPIA (gate `gdpr`)

> **Não é aconselhamento jurídico.** Nada aqui é uma alegação de conformidade.

## O que fazer
```bash
make gdpr-inventory
```
Este comando:
1. gera `docs/legal/DATA_INVENTORY.md` a partir do schema (tabelas/colunas e **candidatos** a PII por heurística de nome);
2. exige `docs/legal/RETENTION_DECISIONS.yaml` preenchido (tabela → finalidade, base legal, retenção, responsável).

Sem decisões humanas devolve `NOT_VERIFIED` e lista o que falta. A classificação final de PII e as bases legais são decisões humanas.

## Template
Copiar `docs/legal/RETENTION_DECISIONS.template.yaml` para `docs/legal/RETENTION_DECISIONS.yaml` e preencher.

## Procedimentos a documentar
- **DSAR (acesso):** `palimpsesto admin export …` (ver `docs/guides/`).
- **Erasure:** `palimpsesto admin erase …` + retenção em `data_lifecycle`.
- **Auditoria:** tabela `audit_log` (append-only, RLS).
- **DPIA:** responder às questões do template com o DPO.
