# Modelo temporal

> Fonte: `temporal/`, `ingest/pipeline.py`, `db/models.py`, `retrieval/temporal.py`, testes.

## Dois eixos

- **Tempo válido** `[valid_from, valid_to)` (inclusivo inferior, **exclusivo** superior; `valid_to NULL` = aberto). `as_of` filtra versões cujo intervalo contém `as_of`. Fuso: datas; `as_of` obrigatório onde relevante.
- **Tempo de ingestão** `ingested_at` (quando entrou no sistema). 
- **Tempo de conhecimento `known_at`: NOT IMPLEMENTED.** Não há reconstrução "o que o sistema sabia em X"; só valid time + `as_of`.

## Semântica `as_of`

`as_of` na recuperação/diff: versão válida em `as_of`. `as_of` default `date.today()` onde aplicável (ver `retrieval.search`). `DiffResult`... `version_a`/`version_b`. `valid_to>valid_from` (CHECK 001). 

## Versões & supersedes

- Ingestão cria `DocumentVersion`; `version_no` (auto próximo ou explícito); `content_hash`; `status`.
- **Auto-close + supersedes** (`_update_version_status` + `_close_previous_versions`): ao inserir nova versão, versões anteriores com `valid_to NULL` são fechadas (`valid_to=valid_from` nova; não sobrescreve `valid_to` explícito) + `status=substituida` + `supersedes` link; `find_supersedes_candidates`. **Nada é destruído; memória temporal preservada.**
- `_update_version_status`: reactivação `revogada`→`vigente`... (ver `temporal/analyzer.py`, `ingest/pipeline.py`; marcado não-verificado em profundidade).
- `GET /supersedes/suggestions`; `POST/GET /diff`; `supersedes.py`.

## Retenção de história

`_close_previous_versions` nunca apaga; `document_versions` preserva tudo; `raw_path` snapshot.

---
*Source of truth: `ingest/pipeline.py::_update_version_status`, `_close_previous_versions`, `temporal/analyzer.py`, `retrieval/temporal.py`.*
