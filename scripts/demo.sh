#!/usr/bin/env bash
# Guided one-command demo (Layer 2): bring up db + ollama, migrate,
# pull models, ingest the synthetic examples and run the showcase.
# All ingested data is synthetic (see examples/) — demo data only.
# Note: this script is not idempotent. Running it twice ingests a
# second copy of every example version; stop the services and reset
# the database yourself if you want a clean slate (nothing is deleted
# automatically here).
set -euo pipefail

# Always run from the repository root, wherever we were invoked from.
cd "$(dirname "$0")/.."

echo "=== Demo do Palimpsesto (dados sintéticos de examples/) ==="
echo "Objetivo: ingerir o exemplo sintético e mostrar, em poucos minutos,"
echo "respostas temporais (as-of), um diff semântico e uma recusa quando"
echo "não há evidência suficiente."

# --- Prerequisites -------------------------------------------------------
echo ""
echo "[1/7] A verificar os pré-requisitos..."
if ! command -v docker >/dev/null 2>&1; then
	echo "Erro: o Docker não foi encontrado." >&2
	echo "Instale o Docker com o plugin Compose e volte a executar: make demo" >&2
	exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
	echo "Erro: 'docker compose' não está disponível." >&2
	echo "Instale o plugin do Docker Compose e volte a executar: make demo" >&2
	exit 1
fi
echo "Docker Compose: encontrado."

if command -v ollama >/dev/null 2>&1; then
	echo "Ollama (CLI no anfitrião): encontrado."
else
	echo "Ollama (CLI no anfitrião): não encontrado — os modelos serão"
	echo "descarregados através do serviço 'ollama' do Docker Compose."
fi

if ! command -v palimpsesto >/dev/null 2>&1; then
	echo "Erro: o comando 'palimpsesto' não foi encontrado." >&2
	echo "Ative o ambiente virtual e instale o projeto, por exemplo:" >&2
	echo '  python3.12 -m venv .venv && source .venv/bin/activate' >&2
	echo '  pip install -e ".[dev]"' >&2
	exit 1
fi
echo "CLI 'palimpsesto': encontrada."

# --- Services ------------------------------------------------------------
echo ""
echo "[2/7] A iniciar os serviços 'db' e 'ollama'..."
docker compose up -d db ollama

echo "A aguardar que a base de dados esteja pronta..."
for _ in $(seq 1 30); do
	if docker compose exec -T db pg_isready -U palimpsesto -d palimpsesto >/dev/null 2>&1; then
		break
	fi
	sleep 2
done
if ! docker compose exec -T db pg_isready -U palimpsesto -d palimpsesto >/dev/null 2>&1; then
	echo "Erro: a base de dados não ficou pronta a tempo." >&2
	echo "Verifique os registos com: docker compose logs db" >&2
	exit 1
fi
echo "Base de dados pronta."

# --- Migrations ----------------------------------------------------------
echo ""
echo "[3/7] A aplicar as migrações (Alembic)..."
if command -v make >/dev/null 2>&1 && [ -f Makefile ]; then
	make setup-db
else
	alembic upgrade head
fi

# --- Models --------------------------------------------------------------
echo ""
echo "[4/7] A descarregar os modelos do Ollama..."
echo "A descarregar 'bge-m3' (embeddings, necessário para a pesquisa)..."
if command -v ollama >/dev/null 2>&1; then
	ollama pull bge-m3
else
	docker compose exec -T ollama ollama pull bge-m3
fi
echo "A descarregar 'qwen2.5:0.5b' (LLM opcional para responder)..."
echo "Nota: o modelo de linguagem é opcional; sem ele, o Palimpsesto"
echo "recorre a excertos das fontes ou recusa responder sem evidência."
if command -v ollama >/dev/null 2>&1; then
	ollama pull qwen2.5:0.5b || echo "Aviso: não foi possível descarregar 'qwen2.5:0.5b'; a demo continua sem LLM."
else
	docker compose exec -T ollama ollama pull qwen2.5:0.5b || echo "Aviso: não foi possível descarregar 'qwen2.5:0.5b'; a demo continua sem LLM."
fi

# --- Ingestion -----------------------------------------------------------
echo ""
echo "[5/7] A ingerir os exemplos sintéticos..."
echo "Aviso: se executar a demo uma segunda vez, as versões dos exemplos"
echo "serão ingeridas outra vez e poderão ficar duplicadas na base de dados."
echo "Esta demonstração não apaga nada automaticamente. Para recomeçar do"
echo "zero, pare os serviços com 'make down' (ou 'make down-volumes' para"
echo "remover também os volumes) e volte a executar 'make demo'."
palimpsesto ingest ./examples/ferias_v1.md --doc "Regulamento de Férias" --valid-from 2023-01-01 --valid-to 2024-08-31
palimpsesto ingest ./examples/ferias_v2.md --doc "Regulamento de Férias" --valid-from 2024-09-01 --valid-to 2025-08-31
palimpsesto ingest ./examples/ferias_v3.md --doc "Regulamento de Férias" --valid-from 2025-09-01
palimpsesto ingest ./examples/manual_colaborador_v4.md --doc "Manual do Colaborador" --valid-from 2024-01-01 --version-no 4

# --- Showcase ------------------------------------------------------------
echo ""
echo "[6/7] Exemplo 1 — pergunta temporal (as-of):"
echo "Esperado: 25 dias úteis em 2025-03-01 (Regulamento v2), com um aviso"
echo "se o Manual do Colaborador v4 (22 dias) for detetado como contraditório."
palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01

echo ""
echo "[7/7] Exemplo 2 — diff semântico entre versões (v1 para v2):"
echo "Esperado: a alteração de 22 para 25 dias úteis entre a v1 e a v2."
palimpsesto diff "Regulamento de Férias" --from 1 --to 2 --verbose

echo ""
echo "Exemplo 3 — pergunta sem evidência nos documentos ingeridos:"
echo "Esperado: recusa com confiança 'no_evidence' (não há qualquer"
echo "documento sobre teletrabalho neste conjunto sintético)."
palimpsesto ask "Qual é a política de teletrabalho?"

echo ""
echo "=== Demo concluída ==="
echo "Para parar os serviços: make down"
echo "Para explorar sem backend: abra examples/playground/index.html"
echo "Nota: todos os dados desta demo são sintéticos (examples/)."
