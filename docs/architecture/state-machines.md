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
    [*] --> agendada : insert (valid_from &gt; hoje)
    [*] --> vigente : insert (valid_from &lt;= hoje, valid_to futuro/nulo)
    [*] --> substituida : insert (valid_to &lt;= hoje)
    agendada --> vigente : reavaliado na ingestao, quando data chega
    agendada --> substituida : nova versao posterior fecha valid_to
    vigente --> substituida : nova versao, explicito NAO sobrescrito, supersedes, ou valid_to &lt;= hoje
    substituida --> [*]
    revogada --> [*] : NENHUM gatilho automatico
```

**`is_valid_at(d)`**: `d >= valid_from AND NOT (valid_to IS NOT NULL AND d >= valid_to)`. **`[valid_from, valid_to)`.** `as_of` recuperação; `valid_to>valid_from` CHECK.

**Não verificado profundamente:** `revogada`→`vigente` reactivação; `agendada`→`substituida` direto; (só transições observadas listadas; não há endpoint de transição manual para `version_status`; ver `docs/hardening/FINDINGS.md`).

**Verificado contra tests:** `tests/test_ingest_pipeline*`, `test_temporal*`, `test_diff*`, migração `valid_to>valid_from`.

## 2. `nli_status` — `llm/nli.py`

`ok` | `unavailable`. `unavailable`=NLI indisponível/falha→`nli_score=0.0`, nunca raise; `ok`=avaliado. **nli_score não é probabilidade calibrada.** (Sem máquina multi-estado.)
```mermaid
stateDiagram-v2
    [*] --> ok : NLI responde (label + score; clamp 0..1)
    [*] --> unavailable : indisponivel/erro, nli_score=0.0, nunca converte em nao-contradicao
```

## 3. `contradiction_status` — `contradictions/states.py` `VALID_TRANSITIONS`, `api/routes/contradictions.PATCH`, `contradictions.service`

**Estados:** `candidata`,`pendente`,`confirmada`,`rejeitada`,`descartada`,`resolvida`. **Inicial `candidata`.**

**`assert_transition(current,target)`**: `current==target` no-op idempotente; senão `can_transition`. `ContradictionStatus(update.status)`→**400** invalid name; `InvalidTransitionError`→**409**. `PATCH` seta `reviewed_by`,`reviewed_at`.

**`VALID_TRANSITIONS`:**
- `candidata` → `descartada`, `pendente`
- `pendente` → `confirmada`, `rejeitada`
- `confirmada` → `resolvida`, `pendente` (**reopen**; `reopen` só confirmada→pendente)
- `descartada`,`rejeitada`,`resolvida` → **terminal**
- `resolvida` também quando uma versão deixa de ser válida (**`resolve_if_inactive`**; **não-verificado em profundidade**).
```mermaid
stateDiagram-v2
    [*] --> candidata : detetado (NLI, tenant)
    candidata --> pendente : review
    candidata --> descartada : review
    pendente --> confirmada : review
    pendente --> rejeitada : review
    confirmada --> resolvida : review
    confirmada --> pendente : reopen
    confirmada --> resolvida : versao deixa de ser valida (resolve_if_inactive)
    descartada --> [*]
    rejeitada --> [*]
    resolvida --> [*]
```

**Verificado contra `tests/test_contradictions*`, `states`, `test_rbac` (`PATCH` editor/`DELETE` admin), 409.**

## 4. Ingest pipeline (`ingest/pipeline.py` `ingest_document`)
```mermaid
stateDiagram-v2
    [*] --> validated : resolve path, path-traversal check, allowed ext
    validated --> snapshot : Snapshot raw raw_path
    snapshot --> parsed : parse PDF DOCX MD TXT, ParseError
    parsed --> versioned : version_no, content_hash, status agendada, insert
    versioned --> status_updated : _update_version_status
    status_updated --> chunks : chunk_document, tenant, embeddings, tsv
    chunks --> contradictions : contradiction pipeline, nli_status, nao quebra
    contradictions --> committed : session.commit atomic, rollback on error
    committed --> [*]
    parsed --> failed : IngestionError, rollback, raise, never silent
    validated --> failed : IngestionError, raise
    failed --> [*]
```

**`_close_previous_*` never breaks ingestion** (`try/except return`; `continue`); embeddings falham→null; contradiction NLI `nli_status`. **`session` commit/rollback** `Database.session`. **RLS WITH CHECK** tenant. **atomicidade** ver FINDINGS.

## 5. Rate limiting (`ratelimit.py`) & auth

Sliding-window `RateLimiter` (`InMemoryStore`) ou `RedisStore` partilhado (Lua atómico) quando `PALIMPSESTO_RATE_LIMIT_REDIS_URL`; `check`→429+`Retry-After`; `reset`. **Startup fail-fast** `require_rls`/auth/CORS.

## 6. Circuit breaker (`llm/client.py`) — verificado no código

Estados por endpoint (`_BREAKERS`):
`closed` (`opened_at=None`) → **open** quando `failures >= PALIMPSESTO_OLLAMA_CIRCUIT_FAILURE_THRESHOLD` → após `PALIMPSESTO_OLLAMA_CIRCUIT_RESET_SECONDS` entra em **half-open** (uma única tentativa) → sucesso volta a `closed`; falha volta a `open`. Em `open` os pedidos falham rápido com `CircuitOpenError` (subclasse de `LLMError`), sem chamada HTTP.

## 7. Tempo de conhecimento (`known_from`/`known_to`, ADR 0002)

- `known_to IS NULL` = **crença atual** (visível por omissão).
- Ao substituir uma versão, a linha antiga passa a `known_to = now()` (fecho do conhecimento) e mantém-se imutável (histórico).
- Consulta com `known_as_of=T`: visível se `known_from <= T < known_to` (ou `known_to NULL`).
- O par `(valid time, knowledge time)` por documento é protegido por uma `EXCLUDE` parcial: não há duas crenças atuais com intervalos de validade sobrepostos.
