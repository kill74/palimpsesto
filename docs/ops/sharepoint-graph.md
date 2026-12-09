# SharePoint / Microsoft Graph (gate `sharepoint`)

> Estado: **NOT_VERIFIED**. Não há credenciais nem tenant aqui.
> **Pressuposto por confirmar:** o conector assume Graph **delta sync** + histórico de versões do drive item.

## Registo da aplicação (least privilege)
1. Criar uma app no Entra ID.
2. Permissões de aplicação: `Sites.Selected` (recomendado) e `Sites.Read.All` só se necessário; conceder admin consent.
3. Dar acesso apenas à biblioteca alvo (`Sites.Selected`).

## Variáveis
```bash
export PALIMPSESTO_GRAPH_TENANT_ID=<tenant>
export PALIMPSESTO_GRAPH_CLIENT_ID=<client>
export PALIMPSESTO_GRAPH_CLIENT_SECRET=<secret>   # via secrets manager em produção
export PALIMPSESTO_GRAPH_SITE_ID=<site-id>
make verify-graph
```

## O que o comando prova
Corre o teste de contrato `-m live` contra o Graph real (paginamento, delta, 429, versões). Sem credenciais devolve `NOT_VERIFIED` com a lista exacta do que falta.

## Configuração de fonte
O mapeamento site/biblioteca → `tenant_id` e o estado de sync (`sharepoint_sync_state`, RLS) estão documentados no conector (`src/palimpsesto/connectors/sharepoint.py`).
