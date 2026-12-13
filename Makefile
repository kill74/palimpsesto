.PHONY: help up down test lint eval clean install setup-db migrate seed demo

.DEFAULT_GOAL := help

# Colors
RED := \033[0;31m
GREEN := \033[0;32m
YELLOW := \033[1;33m
NC := \033[0m # No Color

help: ## Show this help message
	@echo "$(GREEN)Palimpsesto - Base de Conhecimento com Memória Temporal$(NC)"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo ""

# Setup
install: ## Install dependencies
	@echo "$(YELLOW)Installing dependencies...$(NC)"
	pip install -e ".[dev]"

setup-db: ## Setup database
	@echo "$(YELLOW)Setting up database...$(NC)"
	alembic upgrade head
	@echo "$(GREEN)Database setup complete$(NC)"

# Docker
up: ## Start all services
	@echo "$(YELLOW)Starting services...$(NC)"
	docker compose up -d
	@echo "$(GREEN)Services started$(NC)"
	@echo "API: http://localhost:8000"
	@echo "Docs: http://localhost:8000/docs"
	@echo "Postgres: localhost:5432"
	@echo "Ollama: http://localhost:11434"

down: ## Stop all services
	@echo "$(YELLOW)Stopping services...$(NC)"
	docker compose down

down-volumes: ## Stop all services and remove volumes
	@echo "$(YELLOW)Stopping services and removing volumes...$(NC)"
	docker compose down -v

logs: ## Show logs from all services
	docker compose logs -f

# Testing
test: ## Run tests
	@echo "$(YELLOW)Running tests...$(NC)"
	pytest tests/ -v --tb=short -m "not integration and not llm and not live"
	@echo "$(GREEN)Tests passed$(NC)"

test-unit: ## Run unit tests only
	@echo "$(YELLOW)Running unit tests...$(NC)"
	pytest tests/ -v --tb=short -m "not integration and not llm and not live"
	@echo "$(GREEN)Unit tests passed$(NC)"

test-integration: ## Run integration tests only
	@echo "$(YELLOW)Running integration tests...$(NC)"
	pytest tests/ -v --tb=short -m "integration"
	@echo "$(GREEN)Integration tests passed$(NC)"

test-cov: ## Run tests with coverage
	@echo "$(YELLOW)Running tests with coverage...$(NC)"
	pytest tests/ -v --tb=short -m "not integration and not llm and not live" --cov=palimpsesto --cov-report=term-missing --cov-report=html
	@echo "$(GREEN)Coverage report generated$(NC)"

# WP2.7 dependency audit (skips the local editable package itself)
audit: ## pip-audit --skip-editable
	pip-audit --skip-editable

# Linting
bench: ## Reproducible micro-benchmarks -> docs/perf/bench.md
	python scripts/bench.py

mutation: ## Mutation testing on critical modules (needs `pip install cosmic-ray`; floor FLOOR=77)
	@command -v cosmic-ray >/dev/null || (echo "cosmic-ray not installed: pip install cosmic-ray" >&2; exit 1)
	rm -f .mutation.sqlite
	cosmic-ray init mutation.toml .mutation.sqlite
	cosmic-ray exec mutation.toml .mutation.sqlite
	python scripts/mutation_score.py .mutation.sqlite --floor $(or $(FLOOR),77)

restore-drill: ## Local backup+restore drill (needs Postgres; local timings, NOT prod RPO/RTO)
	python -m scripts.ops.backup_restore --source-url $(or $(SOURCE_URL),postgresql://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto) --admin-url $(or $(ADMIN_URL),postgresql://palimpsesto:palimpsesto_dev@localhost:5432/postgres) --tenant $(or $(TENANT),benchmark)

secrets-check: ## Scan tracked files for common secret shapes
	python scripts/check_secrets.py

# ---------------------------------------------------------------------------
# Readiness + human gates (gates.yaml is the single source of truth)
# ---------------------------------------------------------------------------
readiness: ## Run all gates, record status, regenerate readiness pages
	python scripts/readiness.py --record --write
	python scripts/gen_readiness_matrix.py
	python scripts/gen_human_todo.py

human-todo: ## Regenerate docs/HUMAN_TODO.md from the last recorded gate status
	python scripts/gen_human_todo.py

human-progress: ## H1: how many human-verified contradiction pairs (n/40)
	python scripts/verify_gate.py b8_annotations

kappa: ## H2: Cohen's kappa from two human annotators (refuses LLM ids)
	python scripts/verify_gate.py second_reviewer

build-questions-yaml: ## H3: build questions.yaml only from human-reviewed items
	python scripts/verify_gate.py question_review

licence-check: ## H4: enforce documented licence decisions per source
	python scripts/verify_gate.py licences

verify-oidc: ## H5: verify a real OIDC IdP (discovery, JWKS, token claims)
	python scripts/verify_gate.py oidc_idp

verify-db-role: ## H6: verify the production DB role + RLS are effective
	python scripts/verify_gate.py prod_db_role

verify-tls: ## H7: verify TLS chain, expiry, redirect and headers (HOST=...)
	python scripts/verify_gate.py tls_domain --host $(HOST)

restore-drill-remote: ## H8: restore drill against a remote/staging database
	python scripts/verify_gate.py prod_restore

verify-graph: ## H9: live SharePoint/Graph contract test (needs credentials)
	python scripts/verify_gate.py sharepoint

gdpr-inventory: ## H10: generate the GDPR data inventory from the schema
	python scripts/verify_gate.py gdpr

lint: ## Run linters
	@echo "$(YELLOW)Running linters...$(NC)"
	ruff check src/ tests/ benchmark/ scripts/
	@echo "$(GREEN)Lint passed$(NC)"

format: ## Format code
	@echo "$(YELLOW)Formatting code...$(NC)"
	ruff check --fix src/ tests/ benchmark/ scripts/
	ruff format src/ tests/ benchmark/ scripts/
	@echo "$(GREEN)Format complete$(NC)"

typecheck: ## Run type checking
	@echo "$(YELLOW)Running type checking...$(NC)"
	mypy src/palimpsesto/
	@echo "$(GREEN)Typecheck passed$(NC)"

# Evaluation
eval: ## Run benchmark evaluation
	@echo "$(YELLOW)Running evaluation...$(NC)"
	python benchmark/run_eval.py
	@echo "$(GREEN)Evaluation complete$(NC)"

eval-baseline: ## Run baseline comparison
	@echo "$(YELLOW)Running baseline comparison...$(NC)"
	python benchmark/run_eval.py --baseline
	@echo "$(GREEN)Baseline comparison complete$(NC)"

# CLI
ingest: ## Ingest documents
	@echo "$(YELLOW)Ingesting documents...$(NC)"
	palimpsesto ingest ./examples/ --doc "Regulamento de Férias" --valid-from 2023-01-01
	@echo "$(GREEN)Ingestion complete$(NC)"

ask: ## Ask a question
	@echo "$(YELLOW)Asking question...$(NC)"
	palimpsesto ask "Quantos dias de férias tem um trabalhador?" --as-of 2025-03-01

# Cleanup
clean: ## Clean up generated files
	@echo "$(YELLOW)Cleaning up...$(NC)"
	find . -type f -name "*.pyc" -delete
	find . -type d -name "__pycache__" -delete
	find . -type d -name ".pytest_cache" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
	rm -rf .coverage htmlcov
	@echo "$(GREEN)Cleanup complete$(NC)"

# Development
pre-commit: ## Install pre-commit hooks
	@echo "$(YELLOW)Installing pre-commit hooks...$(NC)"
	pre-commit install
	@echo "$(GREEN)Pre-commit hooks installed$(NC)"

# Database migrations
migrate: ## Run database migrations
	@echo "$(YELLOW)Running migrations...$(NC)"
	alembic upgrade head
	@echo "$(GREEN}Migrations complete$(NC)"

migrate-down: ## Rollback database migrations
	@echo "$(YELLOW}Rolling back migrations...$(NC)"
	alembic downgrade -1
	@echo "$(GREEN}Rollback complete$(NC)"

migrate-revision: ## Create new migration
	@echo "$(YELLOW}Creating new migration...$(NC)"
	alembic revision --autogenerate -m "$(msg)"
	@echo "$(GREEN)Migration created$(NC)"

# Fase 2 diff evaluation
eval-diff: ## Run semantic diff evaluation
	@echo "$(YELLOW)Running diff evaluation...$(NC)"
	python benchmark/eval_diff.py benchmark/data/diff_gold.yaml


contradiction-draft: ## Generate annotation draft (NOT gold; NOT invented)
	@echo "$(YELLOW)Generating contradiction draft...$(NC)"
	python benchmark/make_contradiction_draft.py benchmark/data/contradiction_gold.draft.yaml --docs-dir examples

eval-contradictions: ## Phase 3 contradiction eval + calibration (needs contradiction_gold.yaml >=40)
	@echo "$(YELLOW)Running contradiction evaluation...$(NC)"
	python benchmark/eval_contradictions.py benchmark/data/contradiction_gold.yaml

eval-nli: ## Benchmark NLI backends (transformers vs Ollama)
	@echo "$(YELLOW)Running NLI backend benchmark...$(NC)"
	PALIMPSESTO_LLM_MODEL=qwen2.5:0.5b python benchmark/eval_nli_backends.py
	@echo "$(GREEN)Diff evaluation complete$(NC)"

data-fetch: ## Verify corpus from manifest (idempotent; hash drift => error)
	@echo "$(YELLOW)Verifying corpus hashes (no re-fetch; no content committed)...$(NC)"
	python -m scripts.data.build_corpus --root . --verify

eval-contradictions-silver: ## Silver eval (LLM-annotated) of contradiction detection (NOT B8)
	@echo "$(YELLOW)SILVER (LLM-annotated) — NOT B8$(NC)"
	python -m scripts.eval.silver.eval_silver --root . --persist

silver-run: ## LLM silver annotation (real local model; cached; control-gated)
	@echo "$(YELLOW)SILVER (LLM-annotated) — NOT B8$(NC)"
	python -m scripts.eval.silver.run_silver --root . --model $(or $(MODEL),qwen2.5:7b) --model-digest $(or $(DIGEST),845dbda0ea48) --max-calls $(or $(MAX_CALLS),4000)

annotate-sample: ## Stratified blind sample from silver (n=40) feeding human review
	@echo "$(YELLOW)SILVER sample for human validation (blinded) — NOT B8$(NC)"
	python -m scripts.eval.silver.annotate_sample --root . --n $(or $(N),40)

eval-constructed: ## Constructed temporal benchmark exploratory eval (CONSTRUCTED — NOT B8)
	@echo "$(YELLOW)CONSTRUCTED — NOT B8$(NC)"
	python -m scripts.eval.eval_constructed --root . --persist

review-questions: ## PT-PT linguistic review flags for constructed questions (suggestions only)
	@echo "$(YELLOW)CONSTRUCTED question review (LLM flags; NOT human) — NOT B8$(NC)"
	python -m scripts.eval.silver.review_questions --root .

eval-external-nli: ## External NLI proxy (EXTERNAL VALIDATION — NOT B8); synthetic stand-in in CI
	@echo "$(YELLOW)EXTERNAL VALIDATION — NOT B8 — domain/label mismatch$(NC)"
	python -m scripts.data.eval_external_nli --dataset tests/fixtures/eval_synthetic.jsonl --dataset-id synthetic_nli --synthetic --persist

# Seed
seed: ## Seed database with example data
	@echo "$(YELLOW)Seeding database...$(NC)"
	palimpsesto ingest ./examples/ --doc "Regulamento de Férias" --valid-from 2023-01-01
	palimpsesto ingest ./examples/ --doc "Manual do Colaborador" --valid-from 2024-01-01
	@echo "$(GREEN)Seed complete$(NC)"

contradiction-synthetic-smoke: ## SYNTHETIC smoke test (NOT B8; NOT real accuracy; NOT production)
	@echo "$(YELLOW)Synthetic contradiction smoke (NOT real calibration)...$(NC)"
	python benchmark/eval_contradictions.py benchmark/data/contradiction_gold.synthetic.yaml --nli real

benchmark-draft: ## Scaffold Fase4 question draft (NOT gold; NOT invented)
	@echo "$(YELLOW)Scaffolding benchmark draft...$(NC)"
	python benchmark/make_benchmark_draft.py benchmark/data/questions.draft.yaml examples

annotate-contradictions: ## Human review of DA2 candidates (export with ARGS=--export)
	@echo "$(YELLOW)Human annotation — only actual reviews count toward B8$(NC)"
	@test -n "$(ANNOTATOR)" || (echo "Set ANNOTATOR=<your-human-id> (never llm:*)." >&2; exit 1)
	python -m scripts.data.annotate --root . --profile $(or $(PROFILE),reviewer1) --annotator "$(ANNOTATOR)" $(ARGS)


# ---------------------------------------------------------------------------
# Documentation (see docs/ + brief; documentation-only tooling)
# ---------------------------------------------------------------------------
docs-module-map: ## regenerate docs/MODULE_MAP.md
	python scripts/gen_module_map.py

docs-config: ## regenerate docs/reference/configuration.md (from config.py)
	python scripts/gen_config_docs.py

docs-openapi: ## regenerate docs/openapi.json (from app factory, production-safe)
	python scripts/gen_openapi.py

docs-gen: docs-module-map docs-config docs-openapi ## regenerate all generated docs

docs: docs-gen ## build strict site (zero warnings)
	mkdocs build --strict

docs-serve: ## local preview
	mkdocs serve

docs-check: ## all documentation gates
	ruff check src/ tests/ scripts/ benchmark/
	mypy --strict src/
	python -m interrogate -v src/
	pydoclint src/
	mkdocs build --strict
	python -m pytest --doctest-modules src/ -q
	python scripts/gen_config_docs.py && git diff --exit-code docs/reference/configuration.md
	python scripts/gen_openapi.py && git diff --exit-code docs/openapi.json
	python scripts/gen_module_map.py && git diff --exit-code docs/MODULE_MAP.md
	python scripts/gen_readiness_matrix.py && git diff --exit-code docs/hardening/READINESS_MATRIX.md
	python scripts/readiness.py --write && git diff --exit-code PRODUCTION_READINESS.md docs/PRODUCTION_READINESS.md
	python scripts/gen_human_todo.py && git diff --exit-code docs/HUMAN_TODO.md

demo: ## Run the guided demo (Docker + Ollama + synthetic examples)
	./scripts/demo.sh

