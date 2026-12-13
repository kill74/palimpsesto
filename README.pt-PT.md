# Palimpsesto

[English](README.md) | **Português (PT-PT)**

[![CI](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml/badge.svg)](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml) [![Licença: MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue.svg)](LICENSE) [![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml) [![Gate de cobertura de branches: 100%](https://img.shields.io/badge/gate%20de%20cobertura%20de%20branches-100%25-success.svg)](pyproject.toml)

**Uma base de conhecimento com memória temporal para documentos versionados.**

O Palimpsesto responde não só ao que os documentos dizem, mas também ao que diziam numa determinada data, ao que mudou entre versões e em que pontos as fontes se contradizem. Cada resposta assenta em documento, versão, secção, página e data de validade. Quando a evidência é insuficiente, o Palimpsesto recusa-se a adivinhar.

- **Perguntas e respostas temporais (Q&A)** — recuperar a regra que estava em vigor numa determinada data.
- **Comparação semântica de versões** — identificar alterações de significado, não apenas de texto.
- **Deteção de contradições** — encontrar fontes conflituantes válidas ao mesmo tempo.
- **Respostas assentes nas fontes** — citações, confiança, avisos e recusa explícita.
- **Privacidade por predefinição** — apenas modelos locais e serviços configurados.
- **Português europeu em primeiro lugar** — saída em PT-PT e componentes configuráveis, independentes do fornecedor.

Um sistema de RAG convencional pode recuperar um excerto desatualizado ou ignorar documentos em conflito. O Palimpsesto modela as versões dos documentos como linhas do tempo, tornando o tempo e a proveniência parte da recuperação e do raciocínio.

```console
$ palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
25 dias úteis (Regulamento de Férias, v2, §3.1, em vigor desde 2024-09-01).
Aviso: o Manual do Colaborador (v4, p. 12) indica 22 dias. Possível contradição.
```

![Demo sintética em terminal: resposta as-of com aviso de contradição, diff semântico e recusa sem evidência suficiente](docs/assets/demo.gif)

## Conteúdo

- [Capacidades e estado](#capacidades-e-estado)
- [Arquitetura e modelo temporal](#arquitetura-e-modelo-temporal)
- [Stack tecnológica](#stack-tecnológica)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Requisitos e instalação](#requisitos-e-instalação)
- [Configuração](#configuração)
- [Utilização](#utilização)
- [API e CLI](#api-e-cli)
- [Modelo de dados](#modelo-de-dados)
- [Segurança e limitações](#segurança-e-limitações)
- [Avaliação e testes](#avaliação-e-testes)
- [Desenvolvimento e colocação em produção](#desenvolvimento-e-colocação-em-produção)
- [Roadmap](#roadmap)
- [Contribuição e licença](#contribuição-e-licença)

## Capacidades e estado

O estado reflete `main` e o estado atual da CI.

| Área | Capacidades | Estado |
|---|---|---|
| **Ingestão versionada** | Hashes de conteúdo SHA-256, snapshots imutáveis, números de versão, intervalos de validade, `--version-no` opcional, `supersedes_id`, timestamps de ingestão, embeddings por chunk. PDF, DOCX, Markdown, texto, HTML. Endpoint de upload multipart; conector de pasta local; ingestão por watch-folder com polling (estabilidade em 2 polls). | Implementado |
| **Recuperação temporal** | BM25 híbrido em português (`tsvector`/`ts_rank`) e cosseno pgvector, filtrados por `as_of`+`known_as_of` (search/ask/diff/contradictions/supersedes, ADR 0003); `hybrid_alpha`, `min_score`, `top_k`, modo de alinhamento; fallbacks BM25/posicionais. | Implementado |
| **Q&A assente nas fontes** | LLM Ollama, excertos delimitados, citações com fonte/versão/secção/página/data, `confidence`, avisos para múltiplas versões e contradições, salvaguardas contra prompt injection, fallback para excertos. | Implementado |
| **Diff semântico** | Alinhamento de secções (cosseno + `linear_sum_assignment`, fallback posicional); `inalterada`, `adicionada`, `removida`, `alterada_no_significado`, `reformulada_mesmo_significado`; SHA-256; regras numéricas/de data/de negação; NLI simétrico; resumos assentes nas fontes. | Implementado |
| **Substituição** | Deteção de candidatos a `supersedes` (título, similaridade, datas, `revoga`/`altera`/`substitui`/`em vez de`); sugestões pontuadas, nunca aplicadas automaticamente. | Implementado |
| **Contradições** | Candidatos interdocumentos válidos no tempo; `nli_only`/`rules_only`/`hybrid`; NLI simétrico; regras numéricas; negativos difíceis (hard negatives); batching; cache; máquina de estados de revisão; API + avisos em Q&A. | **B1–B7 implementados; B8 aguarda dados verificados por humanos (0/40)** |
| **Conectores** | Pastas locais (v1). SharePoint / Microsoft Graph (sincronização delta, ligado à ingestão). | Local v1; SharePoint v2; tenant Graph em produção **NOT_VERIFIED** |
| **Avaliação** | Baselines reproduzíveis B0–B3, execuções com seed, bootstrap 95%, `eval_runs`; ferramentas de diff / contradições / backend NLI; conjuntos exploratórios **silver** (LLM) e **constructed**. | Pipeline implementado; silver + constructed disponíveis; a avaliação real de B8 exige gold verificado por humanos |
| **Aquisição de dados** | Obtenção validada por manifesto (gates de licença/PII), seleção de documentos com seed, miner independente de alterações, Q&A temporal construído. | Implementado para fontes com licenças verificáveis |

### Backends NLI

O protocolo partilhado `NLIClassifier` (`llm/nli.py`) devolve `NLIResult(label, score, raw_label, nli_status)`:

- **`TransformersNLIClassifier`**: `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`, XNLI multilíngue, inferência em CPU; instalar `.[nli]`.
- **`OllamaNLIClassifier`**: modelo Ollama configurado, chamadas determinísticas, JSON robusto.
- **`FakeNLI`**: backend de teste.

Configurar `nli_backend` + `nli_model`, ou `build_nli_classifier(...)`. Cache `(sha256, sha256, model)`; `predict_batch`. Se um backend não conseguir responder, `nli_status=unavailable` é **explícito — nunca `neutral` silencioso nem zero contradições silenciosas.**

**Divisão da entrada.** `split_sentences` divide excertos longos em limites de frases; frases demasiado longas são cortadas respeitando os espaços, e palavras individuais mais longas do que `max_chars` são fatiadas diretamente.

### Contrato de resposta

As respostas incluem `answer`, `as_of`, `confidence` (`high`, `low`, `no_evidence`), `sources[]`, `warnings[]`, `metadata`. As fontes incluem documento, versão, secção, página, datas de validade, excerto. Sem fonte suficiente → `no_evidence` + recusa, não uma resposta inventada. NLI em falta → `unavailable`; casos de avaliação ausentes → `N/A`, nunca `0.0`.

## Arquitetura e modelo temporal

```mermaid
flowchart TD
    A[Pasta local / conector SharePoint] --> B[Ingestão: hash + snapshot + embeddings]
    B --> C[Parsing + chunking + metadados de versão]
    C --> D[(PostgreSQL 16 + pgvector)]
    D --> E[Recuperação temporal: as_of]
    E --> F[Diff semântico]
    E --> G[Candidatos a contradição]
    G --> H[NLI multilíngue]
    H --> I[Revisão humana]
    E --> J[Respostas assentes nas fontes + avisos]
    E --> S[Sugestões de substituição]
    F --> K[FastAPI + CLI Typer]
    I --> K
    J --> K
    S --> K
```

A aplicação é em camadas, tipada, assíncrona (FastAPI, asyncpg, SQLAlchemy 2 async), com funções pequenas, `mypy --strict`. **Sem rede para além dos serviços configurados.**

### Dados bitemporais

- **Tempo de validade** `valid_from`, `valid_to`: quando uma regra estava em vigor; consultado com `as_of`.
- **Tempo de transação** `ingested_at`: quando o Palimpsesto tomou conhecimento de uma versão.

Uma versão é válida na data `d` quando `valid_from <= d AND (valid_to IS NULL OR d < valid_to)`. Versões revogadas são excluídas. O limite superior de `as_of` é exclusivo.

> A filtragem por `as_of` está implementada. `ingested_at` é guardado. `known_at` ("o que o sistema sabia numa determinada data") está implementado como o filtro `known_as_of` em `/search`, `/ask`, `/diff`, na lista `/contradictions` e em `/supersedes/suggestions` (ADR 0002/0003; omiti-lo mantém a resolução de diff por conteúdo legado). Um `valid_to` explícito definido na criação é reconstruído como aberto para tempos anteriores a uma substituição posterior (aproximação documentada).

### Máquinas de estado

- **Versão:** `agendada → vigente → substituida | revogada`.
- **Contradição:** `candidata → descartada | pendente → confirmada | rejeitada → resolvida`. Transições inválidas → erro; `confirmada → pendente` reabre; `resolvida` quando a versão já não está válida.

## Stack tecnológica

| Camada | Tecnologias |
|---|---|
| **Linguagem / API** | Python 3.12, FastAPI, Pydantic v2, pydantic-settings |
| **CLI** | Typer, Rich |
| **Base de dados** | PostgreSQL 16, pgvector, SQLAlchemy 2 async, Alembic |
| **Drivers** | asyncpg, psycopg2 (Alembic), greenlet |
| **Embeddings** | Ollama `bge-m3` (1024-dim, multilíngue), cosseno pgvector |
| **LLM** | Ollama `qwen2.5` (configurável) |
| **NLI** | Transformers, PyTorch CPU, mDeBERTa/XNLI multilíngue; alternativa Ollama |
| **Diff / numérico** | SciPy (`linear_sum_assignment`), NumPy |
| **Parsing** | pdfplumber, python-docx, Markdown, texto |
| **Qualidade / testes** | pytest, pytest-asyncio, Ruff, mypy strict, pre-commit |
| **Infraestrutura** | Docker, Docker Compose, GitHub Actions |
| **Avaliação** | pipeline reproduzível, seeds fixos, ICs bootstrap |

SharePoint e Rust são opções futuras, não dependências atuais. `pdfplumber` é usado para parsing de PDF.

## Estrutura do projeto

```text
palimpsesto/
├── PALIMPSESTO.md              # Especificação original
├── AGENTS.md                   # Regras para agentes de codificação
├── README.md (EN) / README.pt-PT.md / CHANGELOG.md / LICENSE
├── Makefile                    # Instalação, testes, lint, avaliação
├── Dockerfile / docker-compose.yml
├── pyproject.toml / alembic.ini / .env.example
├── alembic/                    # Migrações 001–011 (004 = row-level security)
├── src/palimpsesto/
│   ├── api/                    # Rotas + esquemas FastAPI
│   ├── cli/                    # Comandos Typer
│   ├── connectors/             # Conector de pasta local
│   ├── ingest/                 # Hashing, snapshots, parsing, chunking
│   ├── retrieval/              # Pesquisa temporal híbrida
│   ├── temporal/               # Alinhamento, diff, resumos, supersedes
│   ├── contradictions/         # Deteção, candidatos, estados de revisão
│   ├── llm/                    # Ollama + backends NLI
│   ├── db/                     # Modelos SQLAlchemy + sessões
│   └── config.py
├── benchmark/                  # Dados gold, diretrizes, scripts de avaliação
├── scripts/                    # data/ fetchers+miner, eval/ ferramentas silver
├── tests/                      # Unitários, API, integração
├── docs/                       # Páginas, relatório, limitações, datasheets data/ + eval/
├── examples/                   # Exemplo sintético de política de férias versionada
├── .github/workflows/          # CI + Pages
└── data/                       # Snapshots locais + corpus obtido (gitignored)
```

## Requisitos e instalação

**Obrigatório:** Python 3.12+, PostgreSQL 16 + pgvector, rede para os serviços configurados. Docker Compose recomendado. **IA local:** Ollama + `bge-m3` (pull). LLM opcional (fallbacks de excerto/recusa).

**Extras opcionais:** `.[nli]` (Transformers + PyTorch CPU); `.[dev]`; `greenlet`/`aiosqlite`.

### Primeiros passos

```bash
git clone https://github.com/kill74/palimpsesto.git
cd palimpsesto
```

**Opção A — Docker Compose (recomendado)**

```bash
make up
ollama pull bge-m3
ollama pull qwen2.5:0.5b      # opcional Q&A / NLI Ollama
```

```bash
docker compose up -d db ollama
docker compose up -d api
ollama pull bge-m3
```

**Opção B — Desenvolvimento local**

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"        # + ".[nli]"
docker compose up -d db ollama
make setup-db                  # alembic upgrade head
ollama pull bge-m3
```

Esquema **apenas via Alembic**. `docker-init.sql` ativa o `pgvector`. Migrações 001–011: `002_contradictions_phase3` aditiva e nullable; `003_tenant_id`; `004_rls` (row-level security); `005_timestamps_not_null`; `006_known_time`; `007_audit_log`; `008_sync_state`; `009_chunk_provenance`; `010_contradiction_indexes`; `011_tenant_known_index`.

**Verificar:** `make test`, `make lint`, `make test-integration`, `palimpsesto health`, `curl localhost:8000/health`, `http://localhost:8000/docs`.

## Configuração

Carregada de `.env` + ambiente; **prefixo `PALIMPSESTO_`.** `.env.example`. **Nunca submeter segredos.**

| Variável | Predefinição | Finalidade |
|---|---|---|
| `PALIMPSESTO_DATABASE_URL` | `postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto` | PostgreSQL (Compose `@db`; Alembic→psycopg2) |
| `PALIMPSESTO_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama |
| `PALIMPSESTO_EMBEDDING_MODEL` | `bge-m3` | Embeddings |
| `PALIMPSESTO_EMBEDDING_DIM` | `1024` | dimensões do vetor |
| `PALIMPSESTO_LLM_MODEL` | `qwen2.5:14b` | LLM (Compose `qwen2.5:0.5b`) |
| `PALIMPSESTO_LLM_TEMPERATURE` | `0.1` | `0.0` respeitado para chamadas determinísticas |
| `PALIMPSESTO_LLM_MAX_TOKENS` | `1024` | tokens de saída |
| `PALIMPSESTO_NLI_BACKEND` | `transformers` | `transformers\|ollama\|fake` |
| `PALIMPSESTO_NLI_MODEL` | `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | Modelo NLI |
| `PALIMPSESTO_RETRIEVAL_TOP_K` | `10` | resultados |
| `PALIMPSESTO_RETRIEVAL_MIN_SCORE` | `0.3` | pontuação mínima |
| `PALIMPSESTO_HYBRID_ALPHA` | `0.5` | 0=BM25, 1=vetor |
| `PALIMPSESTO_CONTRADICTION_THRESHOLD` | `0.7` | limiar de deteção |
| `PALIMPSESTO_DIFF_MIN_SIMILARITY` | `0.3` | alinhamento de secções |
| `PALIMPSESTO_DATA_DIR` | `./data` | snapshots |
| `PALIMPSESTO_CONTACT` | `palimpsesto@example.invalid` | Contacto no `User-Agent` da obtenção de dados (placeholder; definir um real) |
| `PALIMPSESTO_LOG_LEVEL` | `INFO` | logging |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_URL` | _(vazio)_ | URL do webhook de saída para eventos `version.created`/`contradiction.created`; vazio desactiva as notificações |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_SECRET` | _(vazio)_ | Segredo opcional de assinatura HMAC-SHA256 (`X-Palimpsesto-Signature`) |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_TIMEOUT_S` | `5.0` | Timeout (s) dos POSTs do webhook; falhas são registadas, nunca propagadas |
| `PALIMPSESTO_NOTIFICATION_EVENTS` | _(vazio)_ | Lista de eventos permitidos, separada por vírgulas; vazio significa todos os eventos |

`nli_backend=ollama` usa o LLM configurado; `fake` para testes. `POSTGRES_PASSWORD` para o Compose. NLI indisponível → `unavailable`. As notificações são best-effort: falhas são registadas e nunca fazem falhar o pedido.

## Utilização

### 1. Ingerir documentos versionados (exemplo sintético §5)

```bash
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01 --version-no 4
palimpsesto ingest ./docs/ --doc "Regulamento de Férias" --valid-from 2024-09-01 --source-uri <uri> [--valid-to YYYY-MM-DD]
```

### 2. Perguntar, pesquisar, comparar, rever

```bash
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
palimpsesto ask "Qual é a política de teletrabalho?"           # no_evidence
palimpsesto search "dias úteis" --as-of 2025-03-01 --top-k 10
palimpsesto diff "Regulamento de Férias" --from 1 --to 2
palimpsesto diff "Regulamento de Férias" --from 2 --to 3 --verbose
palimpsesto contradictions list --status pendente
palimpsesto contradictions confirm --id 1
palimpsesto contradictions reject --id 1
palimpsesto health
```

Datas ISO `YYYY-MM-DD`; `--from`/`--to` números de versão. Sem evidência → `no_evidence`.

## API e CLI

Base `http://localhost:8000`. `/docs`.

| Método | Endpoint | Finalidade |
|---|---|---|
| `GET` | `/`, `/health` | raiz; estado do serviço + BD |
| `POST` | `/documents` | criar `{title, source_uri?}` |
| `GET` | `/documents`, `/documents/{id}` | listar/obter (`skip`,`limit`) |
| `POST` | `/documents/{id}/versions` | adicionar `{version_no, valid_from, valid_to?, file_path}` |
| `POST` | `/documents/{id}/versions/upload` | upload multipart (`file`, `version_no`, `valid_from`, `valid_to?`) para a raiz incoming do tenant → mesmo pipeline (editor) |
| `GET` | `/documents/{id}/versions`, `/documents/{id}/versions/{vid}` | listar/obter versões |
| `GET` | `/documents/{id}/timeline` | versões com intervalos válido+conhecido, estado, substituição |
| `POST` | `/documents/{id}/versions/{vid}/revoke`, `.../reactivate` | retirar (`revogada`, só estado) / reativar uma versão (editor) |
| `DELETE` | `/documents/{id}` | eliminar em cascata |
| `GET` | `/search` | temporal híbrido (`q`,`as_of`,`top_k`,`min_score`,`hybrid_alpha`) |
| `POST` | `/ask` | `{question, as_of?, confidence_threshold?}` → resposta assente nas fontes |
| `GET`, `POST` | `/diff` | diff semântico por `from`,`to` **ou** `as_of_a`,`as_of_b` (`known_as_of?` limita por crença, ADR 0003) |
| `POST` | `/evidence` | pacote de evidência selado por hash `{question, as_of?, known_as_of?, top_k?, min_score?, hybrid_alpha?}` (verificar offline com `scripts/verify_evidence_pack.py`) |
| `GET` | `/supersedes/suggestions` | candidatos a substituição (`known_as_of?`) |
| `GET` | `/contradictions` | `status`,`as_of`,`known_as_of`,`skip`,`limit` |
| `GET` | `/contradictions/{id}` | obter |
| `PATCH` | `/contradictions/{id}` | `{status, reviewed_by?}`; inválido→409 |
| `DELETE` | `/contradictions/{id}` | eliminar |

`POST /ask`: `answer`,`as_of`,`confidence`,`sources[]`,`warnings[]`,`metadata`. **Diff** `ChangeResponse[]`: `change_type`,`section_a/b`,`similarity`,`nli_ab`,`nli_ba`,`nli_score*`,`nli_available`,`nli_status`,`summary`,`excerpt_before/after`,`alignment_mode`,`is_metadata`,`summary`.

### CLI

```text
palimpsesto ingest <path> --doc <title> --valid-from <YYYY-MM-DD> [--valid-to] [--source-uri] [--version-no]
palimpsesto ask <question> [--as-of <YYYY-MM-DD>]
palimpsesto search <query> [--as-of] [--top-k] [--min-score]
palimpsesto diff <doc-title> (--from <n> --to <n> | --as-of-a <date> --as-of-b <date>) [--known-as-of <datetime>] [--verbose]
palimpsesto watch <folder> --doc <title> --valid-from <YYYY-MM-DD> [--valid-to] [--interval <seconds>]
palimpsesto versions {revoke,reactivate} <doc-title> --version <n>
palimpsesto documents {list,show,timeline} [<doc-title>]
palimpsesto contradictions {list,confirm,reject} [--id] [--status] [--verbose]
palimpsesto health
```

## Modelo de dados

PostgreSQL; **esquema apenas via Alembic.** `tsvector` em português + trigger; `vector(1024)`; enums `version_status`/`contradiction_status` (`values_callable`).

```text
documents(id, title, source_uri, created_at, updated_at)
document_versions(id, document_id, version_no, content_hash, valid_from, valid_to,
    ingested_at, supersedes_id, status, raw_path)
chunks(id, version_id, section, position, page, text, embedding vector(1024), tsv tsvector)
contradictions(id, chunk_a, chunk_b, nli_score, nli_label, status, reviewed_by, reviewed_at,
    created_at, updated_at, nli_status, mode, nli_score_ab, nli_score_ba, as_of, signals JSONB)
eval_runs(id, config_json, metrics_json, git_sha, created_at)
alembic_version
```

```mermaid
erDiagram
    documents ||--o{ document_versions : has
    document_versions ||--o{ chunks : has
    document_versions }o--o| document_versions : supersedes
    chunks ||--o{ contradictions : chunk_a
    chunks ||--o{ contradictions : chunk_b
```

`version_status ∈ {agendada, vigente, substituida, revogada}`. `contradiction_status ∈ {candidata, pendente, confirmada, rejeitada, descartada, resolvida}`.

## Segurança e limitações

### Segurança

- **Privacidade local-first:** modelos locais, sem telemetria, sem chamadas para além dos serviços configurados.
- **Resistência a prompt injection:** documentos delimitados como dados, nunca como instruções; LLM sem ferramentas; não pode anular o estado NLI nem a fundamentação. **Sanitização de tsquery.**
- **Proteção contra path traversal:** `file_path` em `POST /documents/{id}/versions` é resolvido + tem de estar dentro do diretório de dados de ingestão.
- **Fundamentação numérica:** números em resumos gerados são verificados contra os excertos da fonte.
- **Segredos:** `.env`/chaves não são submetidos; `PALIMPSESTO_*`; credenciais seguras de BD; `.gitignore`.
- **Segurança da BD:** Alembic; `002` aditiva; `valid_to>valid_from`.

**Autenticação/autorização (WP1, opt-in):** `PALIMPSESTO_AUTH_MODE=none|api_key|oidc` (predefinição `none`, retrocompatível; `none` recusado em `PALIMPSESTO_ENVIRONMENT=production`). `api_key` exige `PALIMPSESTO_API_KEY`; `oidc` valida JWT contra JWKS (`iss`/`aud`/`exp`, allow-list de algoritmos — `none` nunca aceite, cache TTL + refresh limitado + serve-stale). RBAC fail-closed: `admin>editor>reader`, registry explícito endpoint→role; só `/` e `/health` são públicos. `PALIMPSESTO_REQUIRE_AUTH` legado → `api_key`. **Não expor API/`/docs` publicamente sem auth + restrição de rede.** CORS `*` por predefinição; configurar. Sem certificação de compliance. Ver `docs/adr/` e `.env.example`.

**Isolamento multi-tenant (3 camadas, WP1):** `tenant_id` em documents/document_versions/chunks/contradictions (migração `003`, backfill `default`) e eval_runs (migração `013`); camada 1 filtro ORM `tenant_id` injectado; camada 2 `tenant_id` preenchido nos inserts + cláusula estática em SQL raw; **camada 3 PostgreSQL row-level security** (migração `004_rls`, `tenant_isolation` + FORCE, GUC transacional `app.tenant_id`). **Produção:** usar role PostgreSQL **não-superuser** (RLS inerte para superusers/BYPASSRLS) + `PALIMPSESTO_REQUIRE_RLS=true` (fail-fast). `PALIMPSESTO_DEFAULT_TENANT=default`.

### Limitações conhecidas

- `as_of` e `known_as_of` (`/search`, `/ask`) implementados; `known_as_of` não exposto nos endpoints de diff/contradições; a reconstrução histórica aproxima um `valid_to` explícito (ADR 0002).
- Alinhamento **1↔1** na classificação; split/merge **1→N / N→1 rastreados** como metadados (`match_kind`/`group_id`, rename detetado), sem classificação N:M fundida.
- Regex numérica não é total; fundamentação numérica é necessária, não suficiente.
- NLI não tem disponibilidade/correção garantida; `nli_status=unavailable`.
- Sem embeddings → `positional`; similaridade não é garantia de tipo.
- Secção renomeada→adicionada+removida; `section=None`; ruído de metadados.
- OCR é opt-in (extra `[ocr]` / `Dockerfile.ocr`); precisão no mundo real não verificada (apenas controlo sintético). SharePoint v2 está ligado à ingestão; tenant Graph em produção não verificado.
- **B8 / Fase 4 continua bloqueada por humanos (HUMAN-BLOCKED): 0/40 `human_verified`. Não é produção.** Existem resultados silver (anotados por LLM) e constructed, mas **não são B8**.
- Limiares híbridos não calibrados sem gold (calibração = apenas proxy); o resumo pode usar fallback.

Ver `docs/LIMITATIONS.md`, `docs/limitations.yaml`, `docs/data/DATASHEET.md`, `docs/eval/RESULTS.md`.

## Avaliação e testes

Gold real anotado; **nunca inventar benchmarks.** Testes ≠ precisão. Seeds `42` / `[42,43,44]`.

| Comando | Finalidade | Dados |
|---|---|---|
| `make eval-diff` | diff P/R/F1 + alinhamento; `--nli real\|fake` | `diff_gold.yaml` |
| `make eval-contradictions` | por label, limiar selecionado em dev→test, por modelo, **bootstrap 95%** | `contradiction_gold.yaml` **≥40 verificados por humanos** |
| `make eval-nli` | Transformers vs Ollama: concordância, kappa, tempo de execução | conjunto de avaliação |
| `make eval` | Fase4 B0–B3, 3 seeds, bootstrap, `eval_runs`, precisão não fabricada | `questions.yaml` |
| `make eval-contradictions-silver` | SILVER (anotado por LLM) — NÃO B8: P/R/F1+CIs, cobertura, `calibrated=proxy` | `data/silver/contradictions.silver.yaml` |
| `make eval-constructed` | CONSTRUCTED — NÃO B8: métricas ao nível da recuperação em Q&A temporal | `data/benchmark/questions.draft.yaml` |
| `make data-fetch` | verificar hashes do corpus obtido contra o manifesto (drift → erro) | `data/manifest.yaml` |
| `make annotate-contradictions` | revisão humana (retomável, modo cego); escreve apenas `human_verified` | candidatos DA2 |
| `make annotate-sample` | amostra cega estratificada de 40 itens do silver para validação humana | conjunto silver |

Limiar em **dev**, nunca em test. Sintético apenas smoke. Gold em falta → `blocked`/`N/A`. `make benchmark-draft`, `make contradiction-draft`, `make contradiction-synthetic-smoke`. `benchmark/annotation_guidelines.md`, `docs/report.md`, `docs/LIMITATIONS.md`.

### Estado dos dados e da anotação (honesto)

Avaliado num conjunto silver anotado por LLM (n=54 silver de 160 anotados; 106 `needs_human`; política estrita de concordância; controlos aprovados) e num benchmark temporal construído (n=150); **a validação por humanos de uma amostra aleatória está pendente**. Os anotadores silver são LLMs, não humanos, e não são independentes do modelo. Fontes: dumps da Wikipédia em português (CC BY-SA); EUR-Lex, DRE e ASSIN não utilizados por aguardarem licenças verificáveis (`docs/QUESTIONS.md` Q13–Q17). Nada disto conta como B8: **0/40 `human_verified`**.

### Testes e qualidade

```bash
make test              # sem BD/Ollama reais
make test-unit         # excluir integração
make test-integration  # Docker real; sem mocks
make test-cov
make typecheck         # mypy strict
make lint              # ruff + mypy
```

**Mais de 1600 testes unitários aprovados, 6 ignorados** (testes de integração correm na CI contra PostgreSQL real). BD hermética; `FakeNLI`; mocks. Cobertura unitária com branches **100%**, `fail_under=100`. Testes de mutação em `temporal/classify.py`: 77.12% killed bruto, **92.07% ajustado** após 44 exclusões apenas de anotação provadas mecanicamente (`scripts/annotation_mutants.py`).

## Desenvolvimento e colocação em produção

### Desenvolvimento

```bash
make install format lint typecheck
make migrate migrate-down
make migrate-revision msg="describe change"
make seed pre-commit
```

Código simples e tipado, `mypy --strict`, `ruff`, **commits convencionais**, branch de funcionalidade (não `main`). **Esquema via Alembic + discutir.** `docs/limitations.md`. Sintético assinalado.

### Colocação em produção

```bash
docker compose up -d
alembic upgrade head
uvicorn palimpsesto.api.main:app --host 0.0.0.0 --port 8000
```

Compose `db`+`ollama`+`api`. Docker `pip install -e .[dev]`. Imagem CI + testes em Docker. **GitHub Pages** `docs/index.html` (`main`/`docs`) `https://kill74.github.io/palimpsesto/`.

**Produção (não distribuído):** auth, CORS restritivo, gestor de segredos, backups, logging estruturado, rate limits, TLS, monitorização (NLI), provisionamento de modelos, `local_files_only`, HA/observabilidade. Não é de qualidade de produção.

### Desempenho e escalabilidade

BM25 GIN; pgvector `ivfflat`; `linear_sum_assignment`; filtro de candidatos + `max_pairs`; pool async; `predict_batch`; cache NLI. **Nenhum benchmark medido publicado;** `make eval` p50/p95 quando executado.

## Roadmap

Ver `PALIMPSESTO.md` §15 + `CHANGELOG.md`.

- **Concluído:** F1; F2/2.5; F3 B1–B7; F4 pipeline; F5; lint; Docker; CI; Pages; v0.1.0; SharePoint v2; `known_at`; OCR (opt-in).
- **Em curso:** harness B8 (precisa de dados verificados por humanos); verificação SharePoint/Graph em produção.
- **Disponível agora (NÃO B8):** pipeline de corpus PT-PT real; padrão LLM-silver (54 `llm_silver` / 106 `needs_human`, controlos aprovados); Q&A temporal construído (150 itens, avaliação exploratória); amostra cega de 40 itens para validação humana.
- **Requer dados verificados por humanos:** B8 `contradiction_gold.yaml` ≥40 (`human_verified`); `questions.yaml`; `make eval` real.
- **Adiante:** classificação N:M fundida (split/merge já rastreados como metadados); mDeBERTa offline; por utilizador; Rust `PyO3`.

## Contribuição e licença

Contribuições bem-vindas. Branch a partir de `main`, nunca diretamente; `pip install -e ".[dev,nli]"`; `make test && make lint && make test-integration`; esquema via Alembic + discutir; sem avaliação inventada; `synthetic`; `docs/limitations.md`; PR.

**MIT** © Palimpsesto.

Construído com Python, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, pgvector, asyncpg, Typer, Rich, SciPy, NumPy, pdfplumber, python-docx, Ollama, Hugging Face Transformers, mDeBERTa/XNLI, `bge-m3`, pytest, Ruff, mypy. `PALIMPSESTO.md`. `github.com/kill74/palimpsesto`. RQ1–RQ3, B0–B3, §13. PT-PT.

### Teste rápido de verificação (smoke test)

```bash
make up && ollama pull bge-m3 && make migrate
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01
palimpsesto ask "Quantos dias de férias?" --as-of 2025-03-01
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose
make test && make lint && make test-integration && make eval-diff
```
