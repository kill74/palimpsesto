# CLI `palimpsesto`

> `typer`. `mise exec python@3.12.16 -- python -m palimpsesto.cli.main ...` ou binário. `asyncio.run`. `_DB_AVAILABLE`. 

| comando | o que faz | opções-chave | exit |
|---|---|---|---|
| `ingest` | ingerir doc/folder (pdf/docx/md/txt) | `--doc`,`--valid-from`,`--valid-to`,`--source-uri`,`--version-no`,`--folder`... | 0 / `IngestionError`→1 |
| `ask` | pergunta + resposta com fontes | `--as-of`,... | `no_evidence`...; **`SELECT 1`-independent** |
| `search` | chunks relevantes híbrido | `--as-of`,`--top-k`,`--min-score`,`--hybrid-alpha`,`--output`... |  |
| `diff` | compara 2 versões | `--version-a`,`--version-b`,`--as-of`,... `alignment_mode`... |  |
| `contradictions` | gerir contradições | `--status`,... |  |
| `health` | DB (`SELECT 1`) + Ollama | `--verbose` `_show_verbose`... | **`SELECT 1` falha→print + raise→exit≠0** (não silencioso); Ollama... |

Async `run_*` nested. `_DB_AVAILABLE`. `PALIMPSESTO_*`. **`health` não engole `SELECT 1`.**

---
*Source of truth: `cli/main.py`, `tests/test_cli.py`.*
