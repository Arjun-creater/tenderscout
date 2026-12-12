.DEFAULT_GOAL := help
.PHONY: help env docker-check up down logs ps migrate revision test test-unit test-docker lint fmt typecheck ping fetch fixtures seed analyze match match-report digest mcp-tender mcp-company

help:  ## Show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

env:  ## Create .env from .env.example if missing
	@test -f .env || (cp .env.example .env && echo "created .env")

docker-check:
	@command -v docker >/dev/null 2>&1 || { echo "Docker not found. Install OrbStack (brew install --cask orbstack) or Docker Desktop, open it once, then retry."; exit 1; }
	@docker info >/dev/null 2>&1 || { echo "Docker is installed but not running. Start OrbStack / Docker Desktop, then retry."; exit 1; }

up: env docker-check  ## Build and start the stack
	docker compose up -d --build

down: docker-check  ## Stop the stack (data volumes kept; add -v manually to wipe)
	docker compose down

logs: docker-check  ## Tail api + worker + beat logs
	docker compose logs -f api worker beat

ps: docker-check  ## Show service status
	docker compose ps

migrate: docker-check  ## Apply migrations (inside the api container)
	docker compose exec api alembic upgrade head

revision: docker-check  ## New migration: make revision m="add foo"
	docker compose exec api alembic revision --autogenerate -m "$(m)"

test:  ## All tests (db tests skip if Postgres isn't up)
	uv run pytest -v

test-unit:  ## Only tests that need nothing running
	uv run pytest -v -m "not db"

test-docker: docker-check  ## All tests inside the worker container (real Tesseract)
	docker compose exec worker pytest -v

fixtures:  ## Regenerate fixture PDFs
	uv run python tests/fixtures/make_fixtures.py

lint:  ## ruff + format check + mypy
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy .

fmt:  ## Auto-fix lint and format
	uv run ruff format .
	uv run ruff check --fix .

ping: docker-check  ## Round-trip a Celery task through Redis
	docker compose exec worker celery -A apps.worker.celery_app call ping

fetch: docker-check  ## Run a portal fetch now: make fetch source=gem
	docker compose exec worker celery -A apps.worker.celery_app call fetch_tenders --args='["$(source)"]'

seed: docker-check  ## Demo company + 3 tenders, ingested with real OCR + embeddings
	docker compose exec worker python -m scripts.seed_demo

analyze:  ## Real bid analysis (calls the LLM, costs money): make analyze tender=DEMO-DESKTOPS-2026
	uv run python -m agents.run_bid --tender $(tender)

match:  ## Matching for the demo company now (real LLM; free on Gemini): make match [company=<uuid>]
	uv run python -m agents.run_match run $(if $(company),--company $(company),)

match-report:  ## Matching runs: funnel, tokens, cost vs the no-filter baseline
	uv run python -m agents.run_match report

digest: docker-check  ## Send pending digests now (dev: caught by Mailpit, http://localhost:8025)
	docker compose exec worker python -m agents.run_match digest

mcp-tender:  ## Run tender-mcp over stdio on the host (what Claude Desktop does)
	uv run python -m mcp_servers.tender_mcp

mcp-company:  ## Run company-mcp over stdio on the host
	uv run python -m mcp_servers.company_mcp
