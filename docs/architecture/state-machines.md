# Máquinas de estado

> **Verificado contra o código + testes.** Source of truth indicado por diagrama. Itens não verificados marcados. (Nenhum estado/transição inventado.)

## 1. `version_status` (versões de documento) — `db.models.VersionStatus`, `ingest/pipeline.py`

**Estados:** `agendada`, `vigente`, `substituida`, `revogada`. **Inicial** `agendada`. **`revogada` existe no schema mas NENHUM código o produz automaticamente** (nem endpoint; só pode ser posto por escrita direta; **não-verificado** em produção). 

**`_update_version_status(version)`** (ingestão, depois de insert; `today=date.today()`):
- `if version.valid_from > today` → **`agendada`**
- `elif version.valid_to is not None and today >= version.valid_to` → **`substituida`**
- `else` → **`vigente`**
- seguido de `_close_previous_version(version)`.

**`_close_previous_version(version)`**: `SELECT ... WHERE document_id=X AND id!=vid AND valid_from < version.valid_from`; **`try/except: return`**; para cada `previous` com **`previous.valid_to IS NULL`** (não sobrescreve explícito): `previous.valid_to=version.valid_from; previous.status=substituida; if version.supersedes_id is None: version.supersedes_id=previous.id`. **`valid_to` explícito preservado.**

```mermaid
stateDiagram-v2
    [*] --> agendada : insert
(valid_from > hoje)
    [*] --> vigente : insert
(valid_from<=hoje; valid_to futuro/nulo)
    [*] --> substituida : insert
(valid_to<=hoje)
    agendada --> vigente : (reavaliado na ingestão / quando data chega)
    agendada --> substituida : nova versão posterior fecha
valid_to<=hoje / nova versão valid_from
    vigente --> substituida : nova versão
(valid_to=valid_from nova; valid_to explícito NÃO sobrescrito)
+ supersedes link; OU valid_to<=hoje
    substituida --> [*]
    revogada --> [*] : NENHUM gatilho automático
(revogada não é produzido pelo código)
```

**`is_valid_at(d)`**: `d >= valid_from AND NOT (valid_to IS NOT NULL AND d >= valid_to)`. **`[valid_from, valid_to)`.** `as_of` recuperação; `valid_to>valid_from` CHECK. 

**Não verificado profundamente:** `revogada`→`vigente` reactivação; `agendada`→`substituida` direto... (só transições observadas listadas; não há endpoint de transição manual para `version_status`; ver `docs/hardening/FINDINGS.md`).

**Verificado contra tests:** `tests/test_ingest_pipeline*`, `test_temporal*`, `test_diff*`, migração `valid_to>valid_from`. 

## 2. `nli_status` — `llm/nli.py`

`ok` | `unavailable`. `unavailable`=NLI indisponível/falha/…→`nli_score=0.0`, nunca raise; `ok`=avaliado. **nli_score não é probabilidade calibrada.** (Sem máquina multi-estado.) 

```mermaid
stateDiagram-v2
    [*] --> ok : NLI backend responde
(label + score; score clamp [0,1])
    [*] --> unavailable : backend indisponível / erro / fake sem... 
-> nli_score=0.0; nunca converte em 'não contradição'
```

## 3. `contradiction_status` — `contradictions/states.py` `VALID_TRANSITIONS`, `api/routes/contradictions.PATCH`, `contradictions.service`

**Estados:** `candidata`,`pendente`,`confirmada`,`rejeitada`,`descartada`,`resolvida`. **Inicial `candidata`.** 

**`assert_transition(current,target)`**: `current==target` no-op idempotente; senão `can_transition`. `ContradictionStatus(update.status)`→**400** invalid name; `InvalidTransitionError`→**409**. `PATCH` seta `reviewed_by`,`reviewed_at`. 

**`VALID_TRANSITIONS`:**
- `candidata` → `descartada`, `pendente`
- `pendente` → `confirmada`, `rejeitada`
- `confirmada` → `resolvida`, `pendente` (**reopen**; `reopen` só confirmada→pendente)
- `descartada`,`rejeitada`,`resolvida` → **terminal**
- `resolvida` também quando uma versão deixa de ser válida (**`resolve_if_inactive`** — ver `contradictions/service.py`; **não-verificado em profundidade**).

```mermaid
stateDiagram-v2
    [*] --> candidata : detetado
(NLI; tenant)
    candidata --> pendente : review
    candidata --> descartada : review
    pendente --> confirmada : review
    pendente --> rejeitada : review
    confirmada --> resolvida : review
    confirmada --> pendente : reopen
    confirmada --> resolvida : versão deixa de ser válida (resolve_if_inactive)
    descartada --> [*]
    rejeitada --> [*]
    resolvida --> [*]
```

**Verificado contra `tests/test_contradictions*`, `states`, `test_rbac` (`PATCH` editor/`DELETE` admin), 409.**

## 4. Ingest pipeline (`ingest/pipeline.py` `ingest_document`)

```mermaid
stateDiagram-v2
    [*] --> validated : resolve path;
path-traversal check; allowed ext
    validated --> snapshot : Snapshot raw (raw_path)
    snapshot --> parsed : parse (PDF/DOCX/MD/TXT);
ParseError
    parsed --> versioned : version_no; content_hash;
status agendada + insert
    versioned --> status_updated : _update_version_status
    status_updated --> chunks : chunk_document;
chunks tenant; embeddings (Ollama; n/a->null)
+ tsv trigger
    chunks --> contradictions : contradiction pipeline
(nli_status; não quebra)
    contradictions --> committed : session.commit (Database.session)
atomic; rollback on error
    committed --> [*]
    parsed --> failed : IngestionError; rollback; raise
(never silent)
    validated --> failed : IngestionError; raise
    failed --> [*]
```

**`_close_previous_*` never breaks ingestion** (`try/except return`; `continue`); embeddings falham→null (não bloqueia); contradiction NLI `nli_status`. **`session` commit/rollback** `Database.session`. **RLS WITH CHECK** tenant. `_update_version_status`... **atomicidade**... ver FINDINGS.

## 5. Rate limiting / circuit (`ratelimit.py`) & auth

Sliding-window `RateLimiter`; `check`→429+`Retry-After`; `reset`. **Sem circuit breaker NLI no código** (não documentado como existente); `nli_status`. **Startup fail-fast** `require_rls`/auth/CORS. 
