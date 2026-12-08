# Drill de restauro remoto (gate `prod_restore`)

> O drill local (`make restore-drill`) passa e é **local** — não prova RPO/RTO.

## Pré-requisitos
- Uma BD de staging/produção acessível e uma instância admin para criar a BD temporária.
- Janela combinada (o drill cria e apaga uma BD temporária).
```bash
export SOURCE_URL='postgresql://app:<secret>@<host>:5432/palimpsesto'
export ADMIN_URL='postgresql://admin:<secret>@<host>:5432/postgres'
export TENANT=benchmark
make restore-drill-remote
```

## O que o comando prova
Corre o mesmo drill (migrações, contagem/linhas, hash de conteúdo, RLS efectivo após restauro) e mede o tempo total. `PASS` só se todos os passos passarem.

## Depois do drill
Preencher `docs/ops/rpo-rto.md` com os tempos medidos (não inventar valores) e guardar a saída em `docs/hardening/`.
