# Referência de configuração (gerada)

> Gerado por `scripts/gen_config_docs.py` a partir de `palimpsesto.config.Settings`. **Não editar à mão.** Prefixo de env: `PALIMPSESTO_`.
> Valores por omissão mostrados como `(requerido)` quando não há default.

| variável | tipo | default | descrição |
|---|---|---|---|
| `PALIMPSESTO_API_KEY` | `str | None` | `None` | API key for api_key mode |
| `PALIMPSESTO_API_KEY_READER` | `str | None` | `None` | Optional read-only API key (reader role, default tenant); distinct from the admin api_key |
| `PALIMPSESTO_AUTH_MODE` | `Literal` | `'none'` | Authentication mode: none \| api_key \| oidc |
| `PALIMPSESTO_CONTACT` | `str` | `'palimpsesto@example.invalid'` | Identifying contact used in the data-fetch User-Agent (placeholder; set a real address before fetching) |
| `PALIMPSESTO_CONTRADICTION_THRESHOLD` | `float` | `0.7` | NLI score threshold for contradiction detection |
| `PALIMPSESTO_CORS_ORIGINS` | `list` | `['*']` | CORS allowed origins; restrict in production |
| `PALIMPSESTO_DATA_DIR` | `Path` | `PosixPath('data')` | Data directory for storing files |
| `PALIMPSESTO_DATABASE_URL` | `str` | `'postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto'` | PostgreSQL connection URL with pgvector |
| `PALIMPSESTO_DEFAULT_TENANT` | `str` | `'default'` | Tenant used when auth is disabled (backwards compatible) |
| `PALIMPSESTO_DIFF_MIN_SIMILARITY` | `float` | `0.3` | Minimum similarity for section alignment |
| `PALIMPSESTO_EMBEDDING_DIM` | `int` | `1024` | Embedding vector dimension (bge-m3: 1024) |
| `PALIMPSESTO_EMBEDDING_MODEL` | `str` | `'bge-m3'` | Embedding model name (multilingual) |
| `PALIMPSESTO_ENVIRONMENT` | `Literal` | `'development'` | development \| production \| staging |
| `PALIMPSESTO_GRAPH_DRIVE_ID` | `str | None` | `None` | SharePoint drive/library ID for Graph sync |
| `PALIMPSESTO_GRAPH_SITE_ID` | `str | None` | `None` | SharePoint site ID for Graph sync |
| `PALIMPSESTO_GRAPH_TENANT_ID` | `str | None` | `None` | Tenant scope for Graph sync sessions |
| `PALIMPSESTO_GRAPH_TOKEN` | `str | None` | `None` | Microsoft Graph bearer token for sync |
| `PALIMPSESTO_HYBRID_ALPHA` | `float` | `0.5` | Hybrid search weight (0=BM25, 1=vector) |
| `PALIMPSESTO_LLM_MAX_TOKENS` | `int` | `1024` | Maximum tokens for LLM generation |
| `PALIMPSESTO_LLM_MODEL` | `str` | `'qwen2.5:14b'` | LLM model name for generation |
| `PALIMPSESTO_LLM_TEMPERATURE` | `float` | `0.1` | LLM temperature for generation |
| `PALIMPSESTO_LOCAL_FILES_ONLY` | `bool` | `False` | Offline NLI HF cache |
| `PALIMPSESTO_LOG_FORMAT` | `Literal` | `'text'` | Log output format: text (default) or structured json |
| `PALIMPSESTO_LOG_LEVEL` | `str` | `'INFO'` | Logging level |
| `PALIMPSESTO_MAX_INGEST_BYTES` | `int` | `52428800` | Maximum ingest source file size in bytes; larger files are rejected before parsing |
| `PALIMPSESTO_METRICS_API_KEY` | `str | None` | `None` | Optional key required (X-API-Key/Bearer) to scrape /metrics; required in production when metrics are enabled |
| `PALIMPSESTO_METRICS_ENABLED` | `bool` | `False` | Expose Prometheus /metrics (internal network only; default off) |
| `PALIMPSESTO_NLI_BACKEND` | `Literal` | `'transformers'` | NLI backend: transformers \| ollama \| fake |
| `PALIMPSESTO_NLI_MODEL` | `str` | `'MoritzLaurer/mDeBERTa-v3-base-mnli-xnli'` | NLI model name for contradiction detection |
| `PALIMPSESTO_NOTIFICATION_EVENTS` | `str` | `''` | Comma-separated event types to notify on; empty means all event types |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_SECRET` | `str` | `''` | Optional HMAC-SHA256 signing secret for webhook bodies (X-Palimpsesto-Signature) |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_TIMEOUT_S` | `float` | `5.0` | Timeout (s) for notification webhook POSTs |
| `PALIMPSESTO_NOTIFICATION_WEBHOOK_URL` | `str` | `''` | Outbound webhook URL for event notifications; empty disables notifications |
| `PALIMPSESTO_OCR_ENABLED` | `bool` | `False` | Opt-in OCR for scanned PDF pages |
| `PALIMPSESTO_OCR_LANG` | `str` | `'por'` | Tesseract language(s) for OCR |
| `PALIMPSESTO_OCR_LOW_CONFIDENCE` | `float` | `0.6` | OCR confidence below this is flagged low_confidence |
| `PALIMPSESTO_OIDC_ALGORITHMS` | `list` | (fábrica) | JWT algorithm allow-list; `none` is never accepted |
| `PALIMPSESTO_OIDC_AUDIENCE` | `str | None` | `None` | OIDC expected `aud` claim |
| `PALIMPSESTO_OIDC_ISSUER` | `str | None` | `None` | OIDC expected `iss` claim |
| `PALIMPSESTO_OIDC_JWKS_CACHE_TTL` | `int` | `600` | Seconds to cache the JWKS before refetching |
| `PALIMPSESTO_OIDC_JWKS_MAX_STALE_SECONDS` | `int` | `86400` | Max age of cached JWKS keys served after refresh failures; 0 fails closed on refresh failure |
| `PALIMPSESTO_OIDC_JWKS_URL` | `str | None` | `None` | JWKS endpoint URL |
| `PALIMPSESTO_OIDC_ROLES_CLAIM` | `str` | `'roles'` | Token claim carrying the role list |
| `PALIMPSESTO_OIDC_SCOPES_CLAIM` | `str` | `'scopes'` | Token claim carrying OAuth scopes |
| `PALIMPSESTO_OIDC_TENANT_CLAIM` | `str` | `'tenant_id'` | Token claim carrying the tenant id |
| `PALIMPSESTO_OLLAMA_BASE_URL` | `str` | `'http://localhost:11434'` | Ollama server base URL |
| `PALIMPSESTO_OLLAMA_CIRCUIT_FAILURE_THRESHOLD` | `int` | `5` | Consecutive failures before the circuit opens |
| `PALIMPSESTO_OLLAMA_CIRCUIT_RESET_SECONDS` | `float` | `30.0` | Cooldown before a half-open trial |
| `PALIMPSESTO_OLLAMA_MAX_RETRIES` | `int` | `2` | Retries for transient Ollama/HTTP failures |
| `PALIMPSESTO_OLLAMA_RETRY_BACKOFF` | `float` | `0.5` | Base seconds for exponential backoff with jitter |
| `PALIMPSESTO_OLLAMA_TIMEOUT` | `float` | `120.0` | Timeout (s) for Ollama generation calls |
| `PALIMPSESTO_OTEL_ENABLED` | `bool` | `False` | Enable OpenTelemetry tracing (requires the [otel] extra) |
| `PALIMPSESTO_OTEL_EXPORTER_ENDPOINT` | `str | None` | `None` | OTLP/HTTP trace endpoint (unset = no export) |
| `PALIMPSESTO_OTEL_SERVICE_NAME` | `str` | `'palimpsesto'` | service.name resource attribute for traces |
| `PALIMPSESTO_RATE_LIMIT_AUTH_REQUESTS` | `int` | `20` | Stricter max per window for unauthenticated requests |
| `PALIMPSESTO_RATE_LIMIT_ENABLED` | `bool` | `False` | Enable in-memory rate limiting |
| `PALIMPSESTO_RATE_LIMIT_REDIS_URL` | `str | None` | `None` | Redis URL for a shared rate-limit store (multi-worker); requires the [ratelimit] extra |
| `PALIMPSESTO_RATE_LIMIT_REQUESTS` | `int` | `100` | Max requests per window per client |
| `PALIMPSESTO_RATE_LIMIT_WINDOW_SECONDS` | `int` | `60` | Rate limit window (seconds) |
| `PALIMPSESTO_REQUIRE_AUTH` | `bool` | `False` | Legacy: require API key auth |
| `PALIMPSESTO_REQUIRE_RLS` | `bool` | `False` | Fail fast at startup if the database role bypasses row-level security (superuser/BYPASSRLS) or migration 004_rls is missing |
| `PALIMPSESTO_RETENTION_DEFAULT_DAYS` | `int` | `365` | Default retention window (days) for fully expired documents |
| `PALIMPSESTO_RETRIEVAL_MIN_SCORE` | `float` | `0.3` | Minimum similarity score for retrieval |
| `PALIMPSESTO_RETRIEVAL_TOP_K` | `int` | `10` | Number of chunks to retrieve for search |
| `PALIMPSESTO_SECRETS_DIR` | `str | None` | `None` | Directory of file-backed secrets (PALIMPSESTO_SECRETS_DIR) |

**Regra produção:** `PALIMPSESTO_ENVIRONMENT=production` → `fail_fast_if_insecure_production` (auth `none` recusado; `api_key` exige chave; `oidc` exige issuer/audience/JWKS; `alg=none` nunca; CORS `*` recusado; `PALIMPSESTO_REQUIRE_RLS` recomendado `true`; role BD não-superuser). Fonte: `palimpsesto.config` + `palimpsesto.api.auth`.
