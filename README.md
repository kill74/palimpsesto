# Palimpsesto

> Base de conhecimento com memória temporal. Responde ao que os documentos diziam **numa data concreta**, ao que **mudou** entre versões e a onde **se contradizem**.

```
$ palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01
25 dias úteis (Regulamento de Férias, v2, §3.1, em vigor desde 2024-09-01).
Aviso: o Manual do Colaborador (v4, p. 12) indica 22 dias. Possível contradição.
```

## O que é

Políticas, contratos e regulamentos mudam. As versões antigas e as novas coexistem em pastas e SharePoints. Um RAG convencional trata tudo como um conjunto plano de excertos: responde com a versão errada, não avisa quando duas fontes se contradizem e não sabe dizer o que mudou.

Palimpsesto trata cada documento como uma **linha temporal de versões** com intervalos de vigência, e usa essa estrutura para responder, comparar e auditar.

## Funcionalidades

| # | Funcionalidade | Descrição |
|---|---|---|
| F1 | Ingestão versionada | Hash + snapshot por versão, com `valid_from` / `valid_to` |
| F2 | Pesquisa temporal | Híbrida (BM25 + vetores) com filtro `as_of` |
| F3 | Perguntas e respostas | Resposta com fonte, versão, página e data; recusa sem evidência |
| F4 | Diff semântico | Compara duas versões e classifica as alterações |
| F5 | Substituição | Sugere relações `supersedes` entre documentos |
| F6 | Contradições | Candidatos por similaridade, NLI e revisão humana |
| F7 | Conectores | Pasta local (v1); SharePoint via Microsoft Graph (v2) |
| F8 | Avaliação | Pipeline reproduzível sobre o benchmark |

## Arquitetura

```mermaid
flowchart TD
    A[Conectores: pasta / SharePoint] --> B[Ingestão: hash + snapshot]
    B --> C[Parsing + chunking com metadados de versão]
    C --> D[(PostgreSQL + pgvector)]
    D --> E[Motor temporal: as_of / known_at]
    E --> F[Diff semântico]
    E --> G[Candidatos a contradição]
    G --> H[NLI multilingue]
    H --> I[Fila de revisão humana]
    E --> J[Respostas com fontes]
    F --> K[API FastAPI + CLI]
    I --> K
    J --> K
```

## Modelo Temporal (Bitemporal)

Cada versão tem dois eixos:
- **Vigência** (`valid_from`, `valid_to`): quando a regra valia no mundo real. É o que `--as-of` filtra.
- **Conhecimento** (`ingested_at`): quando o sistema tomou conhecimento da versão. O `--known-at` permite auditar "o que o sistema sabia nessa data".

## Stack

- **Linguagem:** Python 3.12
- **API / CLI:** FastAPI + Pydantic v2 / Typer
- **Base de dados:** PostgreSQL 16 + pgvector; SQLAlchemy 2 + Alembic
- **Modelos locais:** Ollama (LLM); embeddings multilingues (`bge-m3`); NLI multilingue (`mDeBERTa-v3-base-xnli`)
- **Parsing:** `pdfplumber`, `python-docx`, Markdown
- **Qualidade:** pytest, ruff, mypy, pre-commit, GitHub Actions

## Instalação

### Pré-requisitos

- Docker e Docker Compose
- Python 3.12+

### Com Docker (recomendado)

```bash
# Clonar o repositório
git clone https://github.com/youruser/palimpsesto.git
cd palimpsesto

# Arrancar serviços
make up

# Verificar saúde
palimpsesto health
```

### Desenvolvimento Local

```bash
# Instalar dependências
make install

# Configurar base de dados
make setup-db

# Arrancar serviços
make up
```

## Uso

### Ingerir Documentos

```bash
# Ingerir um ficheiro
palimpsesto ingest ./docs/regulamento_ferias.md \
  --doc "Regulamento de Férias" \
  --valid-from 2024-09-01 \
  --valid-to 2025-08-31

# Ingerir uma pasta
palimpsesto ingest ./docs/ \
  --doc "Regulamento de Férias" \
  --valid-from 2024-09-01
```

### Fazer Perguntas

```bash
# Pergunta com data
palimpsesto ask "Quantos dias de férias tem um trabalhador?" \
  --as-of 2025-03-01

# Pergunta sem data (usa data atual)
palimpsesto ask "Qual é a política de teletrabalho?"
```

### Pesquisar

```bash
# Pesquisa simples
palimpsesto search "dias de férias"

# Pesquisa com filtro temporal
palimpsesto search "dias de férias" --as-of 2025-03-01
```

### Comparar Versões

```bash
palimpsesto diff "Regulamento de Férias" --from 1 --to 2
```

### Gerir Contradições

```bash
# Listar contradições
palimpsesto contradictions list

# Listar por estado
palimpsesto contradictions list --status pendente

# Confirmar contradição
palimpsesto contradictions confirm --id 1

# Rejeitar contradição
palimpsesto contradictions reject --id 1
```

## API REST

### Endpoints Principais

| Método | Rota | Função |
|---|---|---|
| GET | `/health` | Estado do serviço |
| POST | `/documents` | Cria documento |
| POST | `/documents/{id}/versions` | Adiciona versão |
| GET | `/search?q=&as_of=` | Pesquisa híbrida com filtro temporal |
| POST | `/ask` | Pergunta com `as_of` opcional |
| GET | `/diff?doc=&from=&to=` | Diff semântico entre versões |
| GET | `/contradictions?status=` | Lista contradições |
| PATCH | `/contradictions/{id}` | Confirma ou rejeita |

### Exemplo de Resposta `/ask`

```json
{
  "answer": "25 dias úteis.",
  "as_of": "2025-03-01",
  "confidence": "high",
  "sources": [
    {
      "document": "Regulamento de Férias",
      "version": 2,
      "section": "3.1",
      "page": 4,
      "valid_from": "2024-09-01",
      "excerpt": "..."
    }
  ],
  "warnings": [
    { "type": "possible_contradiction", "contradiction_id": 17 }
  ]
}
```

## Exemplo de Referência

Veja [`examples/`](./examples/) para o conjunto sintético completo usado em testes e demonstrações.

| Documento | Versão | Vigência | Conteúdo |
|---|---|---|---|
| Regulamento de Férias | v1 | 2023-01-01 → 2024-08-31 | 22 dias úteis |
| Regulamento de Férias | v2 | 2024-09-01 → 2025-08-31 | 25 dias úteis |
| Regulamento de Férias | v3 | 2025-09-01 → | 25 dias + 1 por 5 anos |
| Manual do Colaborador | v4 | 2024-01-01 → | 22 dias úteis |

## Benchmark

Veja [`benchmark/`](./benchmark/) para o benchmark em PT-PT com perguntas anotadas.

## Desenvolvimento

```bash
# Testes
make test

# Lint
make lint

# Type checking
make typecheck

# Formatação
make format

# Avaliação
make eval
```

## Estrutura do Repositório

```
palimpsesto/
├── README.md
├── PALIMPSESTO.md              # Documento completo do projeto
├── AGENTS.md                   # Notas para agentes de código
├── LICENSE                     # MIT
├── Makefile                    # up, test, lint, eval
├── docker-compose.yml
├── pyproject.toml
├── .github/workflows/ci.yml
├── src/palimpsesto/
│   ├── api/                    # rotas FastAPI
│   ├── cli/                    # comandos Typer
│   ├── connectors/             # folder, sharepoint
│   ├── ingest/                 # hash, snapshot, parsing, chunking
│   ├── retrieval/              # híbrido + filtro temporal
│   ├── temporal/               # as_of, known_at, diff, supersedes
│   ├── contradictions/         # candidatos, NLI, revisão
│   ├── llm/                    # cliente Ollama, prompts
│   ├── db/                     # modelos, migrações
│   └── config.py
├── benchmark/
│   ├── data/                   # documentos, versões, perguntas
│   ├── annotation_guidelines.md
│   ├── run_eval.py
│   └── README.md
├── tests/
├── docs/
│   └── report.md               # relatório curto (2–4 págs.)
└── examples/                   # conjunto sintético
```

## Licença

MIT License - veja [LICENSE](./LICENSE) para detalhes.
