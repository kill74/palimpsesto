# Backup, PITR e drill de restauro

> **Tempos locais, NÃO RPO/RTO de produção.** O drill corre nesta máquina sobre um dataset pequeno.

## Backup lógico
`pg_dump -Fc` (formato custom, restaurável com `pg_restore`). O drill guarda o dump com **SHA-256** para integridade.

## PITR (point-in-time recovery)
Config de exemplo em `deploy/postgres/postgresql.conf.pitr` (`wal_level=replica`, `archive_mode=on`, `archive_command`, `archive_timeout`). Base backup + arquivo de WAL permitem restaurar a um instante. **Requer configuração no servidor e armazenamento do arquivo — decisão de infraestrutura (humano).**

## Drill automatizado de restauro
`scripts/ops/backup_restore.py` (e `.github/workflows/nightly-drill.yml`, nightly/dispatch):
1. `pg_dump` da origem → dump com SHA-256.
2. Cria BD scratch, `pg_restore`.
3. Verifica: **revisão Alembic = head**, **contagem de linhas** e **checksum dos `content_hash`** iguais à origem, **RLS ainda isola** (role `app`: com `app.tenant_id` vê N; sem GUC vê 0).
4. Remove o BD scratch (sempre).

Comando local (Postgres a correr):
```bash
python -m scripts.ops.backup_restore \
  --source-url postgresql://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto \
  --admin-url  postgresql://palimpsesto:palimpsesto_dev@localhost:5432/postgres \
  --app-role-url 'postgresql://app:app_dev@localhost:5432/{dbname}' \
  --tenant benchmark
```

### Resultado real do drill (2026-12-06, local)
- Origem/restaurado: 2 documentos, 2 versões, hash `9fe84b4f…` (iguais).
- Revisão restaurada = `005_timestamps_not_null` = head.
- RLS: com tenant = 2 linhas; sem GUC = 0 linhas → **isola**.
- `checks`: migration_head_matches, documents_match, versions_match, content_hash_matches, rls_isolates → **todos true, `passed: true`**.
- Tempos: backup 0.04 s · restore 0.42 s · verify 0.22 s (dataset pequeno; **não** RPO/RTO de produção).
- Aviso tolerado e registado: `SET transaction_timeout` (pg_dump 18 vs servidor 16) — classificado por `classify_restore_errors`, qualquer outro erro falha o drill.

## O que ainda é humano
Drill de restauro **em produção/staging** com Postgres+pgvector real, definição de **RPO/RTO**, e teste do arquivo WAL/PITR. Ver `docs/HUMAN_TODO.md`.
