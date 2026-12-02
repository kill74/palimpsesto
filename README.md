<div align="center">

# Palimpsesto

### Base de conhecimento com memória temporal · Temporal knowledge base

[![CI](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml/badge.svg)](https://github.com/kill74/palimpsesto/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![mypy](https://img.shields.io/badge/mypy-strict-success.svg)](https://mypy-lang.org/)
[![Ruff](https://img.shields.io/badge/lint-ruff-261230.svg)](https://github.com/astral-sh/ruff)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688.svg)](https://fastapi.tiangolo.com/)
[![Palimpsesto v0.1.0](https://img.shields.io/badge/release-v0.1.0-blue.svg)](https://github.com/kill74/palimpsesto/releases)

**Responde ao que os documentos diziam *numa data concreta*, ao que *mudou* entre versões e a onde *se contradizem.***

</div>

---

## 📜 O que é

Políticas, contratos e regulamentos mudam. As versões antigas e as novas coexistem em pastas e SharePoints. Um **RAG convencional** trata tudo como um conjunto plano de excertos: responde com a **versão errada**, não avisa quando duas fontes **se contradizem** e não sabe dizer **o que mudou**.

**Palimpsesto** trata cada documento como uma **linha temporal de versões** com intervalos de vigência, e usa essa estrutura para **responder, comparar e auditar** — com **fontes, versão, secção, página e data**; **recusa sem evidência**; **privado por defeito** (modelos locais, nada sai da máquina sem configuração); **português europeu (PT-PT)**.

```console
$ palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
25 dias úteis (Regulamento de Férias, v2, §3.1, em vigor desde 2024-09-01).
Aviso: o Manual do Colaborador (v4, p. 12) indica 22 dias. Possível contradição.
```

## 🧭 Posicionamento

| Abordagem | O que faz | O que **não** faz |
|---|---|---|
| RAG convencional | Pesquisa semântica sobre excertos | Ignora versões/vigência; não deteta contradições |
| Versionamento SharePoint / Git | Guarda histórico | Não responde semânticamente nem deteta contradições |
| Memória temporal (ex. Graphiti) | Modela factos no tempo | Não desenhado p/ documentos versionados com vigência + PT-PT |
| **Palimpsesto** | `as_of`, diff semântico, contradições, substituição, fontes | Não faz OCR nem edição; **não inventa** dados/resultados |

## ✨ Funcionalidades

| # | Funcionalidade | Estado |
|---|---|---|
| **F1** | Ingestão versionada (hash + snapshot, `valid_from`/`valid_to`, `known_at`) | ✅ |
| **F2** | Pesquisa temporal híbrida (**BM25 + vetores pgvector** + `as_of`) | ✅ |
| **F3** | Perguntas/respostas com fonte, versão, secção, página, data; **recusa sem evidência**; `confidence`; **`warnings`** | ✅ |
| **F4** | **Diff semântico**: alinhamento (cosine + `scipy`, 1↔1, fallback posicional), `inalterada/adicionada/removida/alterada_no_significado/reformulada_mesmo_significado`, NLI bidirecional, resumo + **grounding** | ✅ |
| **F5** | **Substituição** `supersedes` (sinais; sugestão nunca automática) | ✅ |
| **F6** | **Contradições**: candidatos vigentes cross-doc; `nli_only/rules_only/hybrid`; **simétrico**; `nli_status=unavailable` **nunca 0**; **estados §7**; revisão humana; `PATCH` | ✅ (**B8** calibração *bloqueada por dados*) |
| **F7** | Conectores pasta local (v1); SharePoint/Microsoft Graph (v2) | 🟡 v1 |
| **F8** | **Avaliação** reproduzível `make eval`, baselines B0–B3, métricas §13, 3 seeds + bootstrap 95%; `eval_diff`, `eval_contradictions`, `eval_nli_backends` | ✅ pipeline; **`make eval` bloqueado por dados** |

## 🧠 Modelo temporal (bitemporal)

Cada versão tem dois eixos; uma versão é **vigente** em `d` se `valid_from <= d AND (valid_to IS NULL OR d < valid_to)`:

- **Vigência** `valid_from` / `valid_to` — quando a regra valia no mundo; `--as-of`. 
- **Conhecimento** `ingested_at` — quando o sistema tomou conhecimento; `known_at`. 
- Nova versão com `valid_from` posterior fecha `valid_to` da anterior (a não ser indicado). **Estados:** `agendada→vigente→substituida/revogada` (mantém-se consultável via `as_of`). 

## 🏗️ Arquitetura

```mermaid
flowchart TD
    A[Conectores: pasta / SharePoint] --> B[Ingestão: hash + snapshot + embeddings]
    B --> C[Parsing + chunking + metadados de versão]
    C --> D[(PostgreSQL 16 + pgvector)]
    D --> E[Motor temporal: as_of / known_at]
    E --> F[Diff semântico F4]
    E --> G[Candidatos a contradição F6]
    G --> H[NLI multilingue]
    H --> I[Fila de revisão humana]
    E --> J[Respostas com fontes F3 + warnings]
    E --> S[Substituição F5]
    F --> K[API FastAPI + CLI Typer]
    I --> K
    J --> K
    S --> K
```

`docker compose up`. **Sem rede além de serviços configurados** (Postgres, Ollama, HF-cache). **Prompt injection:** documentos são **dados**, delimitados, **nunca instruções**; LLM sem ferramentas.

## 📦 Stack

**Python 3.12** · **FastAPI + Pydantic v2 + Typer** · **PostgreSQL 16 + pgvector; SQLAlchemy 2 + Alembic** · **Ollama** (`qwen2.5`, `bge-m3`) · **NLI multilingue** `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (**CPU eval + seeds**, extra `[nli]`) · **scipy** · **pdfplumber, python-docx, Markdown** · **pytest, ruff, mypy strict, pre-commit, GitHub Actions**. **Modelos configuráveis; sem fornecedor único.**

## 🚀 Instalação / Quickstart

```bash
# Requisitos: Python 3.12+, Docker + Compose
git clone https://github.com/kill74/palimpsesto.git && cd palimpsesto
make up                                  # Postgres + pgvector + Ollama + API
docker compose up -d db ollama
ollama pull bge-m3                       # embeddings
ollama pull qwen2.5:0.5b                 # LLM/NLI/resumo (opcional; sem ele fallback)
alembic upgrade head                     # migrations (schema só via Alembic)
pip install -e ".[nli]"                  # opcional: transformers + torch (NLI real)
```

```bash
# Ingerir (secção 5 sintética)
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01 --version-no 4

# Perguntar / pesquisar / diff / contradições
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
palimpsesto search "dias úteis" --as-of 2025-03-01
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose
palimpsesto contradictions list --status pendente --verbose
palimpsesto health
```

**API FastAPI** `http://localhost:8000` · **docs** `/docs`. `POST /documents`, `POST /documents/{id}/versions`, `GET /search`, `POST /ask`, `GET /diff`, `GET/PATCH /contradictions`, `GET /supersedes/suggestions`, `GET /health`.

## 🧪 Qualidade

```bash
make test                 # pytest (261+ + 4 skipped hermetic)
make test-unit            # sem integração
make test-integration     # docker compose real (db+ollama+api), sem mocks
make lint                 # ruff + mypy --strict
make format
make test-cov
make eval                 # Fase4 (bloqueado sem benchmark anotado; NÃO inventa)
make eval-diff make eval-contradictions make eval-nli make contradiction-draft make contradiction-synthetic-smoke
```

**295+ testes; ruff limpo; mypy strict;** `@pytest.mark.integration`. **Sem `TODO`s soltos; schema só via Alembic.**

## 🔬 Avaliação & honestidade

- `make eval-diff`, `make eval-contradictions`, `make eval-nli`, `make eval`. **NÃO inventam dados.** 
- **B8** `contradiction_gold.yaml` ≥40 **anotados por ti**; **`make benchmark-draft`**; Fase4 `questions.yaml` 10–20 docs + 100–200 Q PT-PT §12. 
- **`nli_status=unavailable` nunca 0; N/A quando sem casos; `alignment_mode`; `nli_score`; `nli_available`.** 
- `docs/limitations.md`, `docs/report.md`, `benchmark/annotation_guidelines.md`. 

## 📁 Estrutura

```
src/palimpsesto/{api,cli,connectors,ingest,retrieval,temporal,contradictions,llm,db} + config.py
alembic/  benchmark/{data,eval_diff,eval_contradictions,eval_nli_backends,run_eval,make_*_draft}  tests/  docs/  examples/  .github/
```

## 📝 Licença

[MIT](./LICENSE). © Palimpsesto. **Não production-grade ainda; NÃO inventa dados.**
