.DEFAULT_GOAL := help
.PHONY: help env docker-check up down logs ps migrate revision create-user test test-unit test-docker lint fmt typecheck ping fetch fixtures seed analyze match match-report digest eval-dataset eval eval-report eval-schedule eval-unschedule tracing-up tracing-down mcp-tender mcp-company web-install web web-docker web-test web-types web-check images images-check images-push footprint live-env live-up live-down live-ps live-logs live-seed live-user live-demo live-demo-pin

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

create-user: docker-check  ## A login for an existing company: make create-user email=you@firm.in [name="Your Name"] [company=<uuid>]
	docker compose exec api python -m scripts.create_user --email "$(email)" $(if $(name),--name "$(name)",) $(if $(company),--company $(company),)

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

# --- Web app (apps/web, Next.js). Node from ~/.local/node if it isn't on PATH yet.
WEB_PATH := PATH="$(HOME)/.local/node/bin:$$PATH" NEXT_TELEMETRY_DISABLED=1

eval-dataset:  ## Regenerate the eval tenders (YAML labels + PDFs) from evals/dataset/author.py
	uv run python -m evals.dataset.author

EVAL_ARGS = $(if $(fake),--fake) $(if $(limit),--limit $(limit)) $(if $(tenders),--tenders $(tenders)) $(if $(companies),--companies $(companies)) $(if $(run),--run $(run)) $(if $(reset),--reset-db)

# provider= / model= apply to this command only (docker exec -e), so the app keeps its .env model.
EVAL_ENV = $(if $(provider),-e LLM_PROVIDER=$(provider)) $(if $(model),-e LLM_MODEL=$(model))

eval: docker-check  ## Eval: 40 tenders (30 core + 10 hard) x 3 companies (resumable). fake=1 limit=3 tenders=T05 companies=weak model=...
	docker compose exec $(EVAL_ENV) worker python -m evals.run_evals $(EVAL_ARGS)

eval-report: docker-check  ## Rewrite the eval report from saved runs: make eval-report [fake=1] [run=<name>]
	docker compose exec $(EVAL_ENV) worker python -m evals.run_evals --report-only $(EVAL_ARGS)

# Daily resume of the Gemini evals at 14:00 local (after the free-tier quota
# resets at midnight Pacific), as a macOS launchd agent. launchd may not read
# ~/Desktop, so the script is copied out of the repo; see scripts/eval_daily.sh.
SCHED_LABEL = com.tenderscout.eval-daily
SCHED_DIR = $(HOME)/Library/Application Support/TenderScout
SCHED_PLIST = $(HOME)/Library/LaunchAgents/$(SCHED_LABEL).plist
SCHED_LOG = $(HOME)/Library/Logs/TenderScout/eval-daily.log

eval-schedule:  ## Run the Gemini evals daily at 14:00 (macOS launchd); log in ~/Library/Logs/TenderScout
	mkdir -p "$(SCHED_DIR)" "$(HOME)/Library/Logs/TenderScout"
	install -m 755 scripts/eval_daily.sh "$(SCHED_DIR)/eval_daily.sh"
	printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
	  '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
	  '<plist version="1.0"><dict>' \
	  '<key>Label</key><string>$(SCHED_LABEL)</string>' \
	  '<key>ProgramArguments</key><array><string>/bin/bash</string><string>$(SCHED_DIR)/eval_daily.sh</string></array>' \
	  '<key>StartCalendarInterval</key><dict><key>Hour</key><integer>14</integer><key>Minute</key><integer>0</integer></dict>' \
	  '<key>StandardOutPath</key><string>$(SCHED_LOG)</string>' \
	  '<key>StandardErrorPath</key><string>$(SCHED_LOG)</string>' \
	  '</dict></plist>' > "$(SCHED_PLIST)"
	plutil -lint "$(SCHED_PLIST)"
	-launchctl bootout gui/$$(id -u)/$(SCHED_LABEL) 2>/dev/null
	launchctl bootstrap gui/$$(id -u) "$(SCHED_PLIST)"
	@echo "Scheduled daily at 14:00. Run now: launchctl kickstart gui/$$(id -u)/$(SCHED_LABEL)"
	@echo "Log: $(SCHED_LOG)"

eval-unschedule:  ## Stop the daily eval job
	-launchctl bootout gui/$$(id -u)/$(SCHED_LABEL)
	@echo "Stopped. To remove it for good, delete:"
	@echo "  $(SCHED_PLIST)"
	@echo "  $(SCHED_DIR)/eval_daily.sh"

tracing-up: docker-check  ## Start Phoenix (trace viewer) on http://localhost:6006; set TRACING_* in .env first
	docker compose --profile tracing up -d phoenix
	docker compose up -d --force-recreate worker tender-mcp company-mcp  # pick up TRACING_* from .env
	@echo "Phoenix: http://localhost:6006"

tracing-down: docker-check  ## Stop Phoenix (traces are kept in a volume)
	docker compose --profile tracing stop phoenix

web-install:  ## Install the web app's packages
	cd apps/web && $(WEB_PATH) npm ci

web:  ## Run the web app on http://localhost:3000 (needs the API: make up)
	cd apps/web && $(WEB_PATH) npm run dev

web-docker: docker-check  ## The web app as a production container on http://localhost:3000 (stop make web first)
	docker compose --profile web up -d --build web

web-test:  ## Web unit tests (Vitest)
	cd apps/web && $(WEB_PATH) npm test

web-types:  ## Regenerate the web app's API types after changing an API model
	uv run python -m scripts.export_openapi
	cd apps/web && $(WEB_PATH) npm run api:types

web-check:  ## Web: types, lint, tests, production build
	cd apps/web && $(WEB_PATH) npm run typecheck && $(WEB_PATH) npm run lint && $(WEB_PATH) npm test && $(WEB_PATH) npm run build

# --- prebuilt images (Docker Hub) ----------------------------------------------------
# One repository, two tags per build: app-<commit> and web-<commit> (plus
# app-latest / web-latest). A single repo stays free even when it's private.
IMAGE_REPO ?= arjun394/tenderscout
IMAGE_PLATFORM ?= linux/amd64
TAG ?= $(shell git rev-parse --short HEAD)

images: docker-check  ## Build the server images: make images [IMAGE_PLATFORM=linux/arm64]
	@git diff --quiet HEAD -- . ':!evals/results' || { echo "Commit first: the image tag is the commit ($(TAG))."; exit 1; }
	docker build --platform $(IMAGE_PLATFORM) --build-arg INSTALL_DEV=false -t $(IMAGE_REPO):app-$(TAG) -t $(IMAGE_REPO):app-latest .
	docker build --platform $(IMAGE_PLATFORM) --build-arg API_URL=http://api:8000 -t $(IMAGE_REPO):web-$(TAG) -t $(IMAGE_REPO):web-latest apps/web

# --- live site on this computer (Cloudflare Tunnel) ----------------------------------
# The production stack under its own project name and settings file, so it runs
# next to the dev stack (`make up`) without sharing containers, volumes or .env.
LIVE = ENV_FILE=.env.live docker compose -p tenderscout-live --env-file .env.live -f docker-compose.prod.yml -f docker-compose.tunnel.yml

live-env:  ## Create .env.live for the live site: make live-env domain=tenderscout.in
	@sh scripts/live_env.sh $(or $(domain),tenderscout.in)

live-up: docker-check  ## Build and start the live site behind Cloudflare Tunnel
	@test -f .env.live || { echo "No .env.live yet: make live-env first (docs/deploy.md)."; exit 1; }
	$(LIVE) up -d --build

live-down: docker-check  ## Stop the live site (data kept)
	$(LIVE) down

live-ps: docker-check  ## Live site: service status
	$(LIVE) ps

live-logs: docker-check  ## Live site: tail api, worker and tunnel logs
	$(LIVE) logs -f api worker cloudflared

live-seed: docker-check  ## Live site: demo company + 3 tenders
	$(LIVE) exec worker python -m scripts.seed_demo

live-user: docker-check  ## Live site: a login: make live-user email=you@firm.in [name=...] [company=<uuid>]
	$(LIVE) exec api python -m scripts.create_user --email "$(email)" $(if $(name),--name "$(name)",) $(if $(company),--company $(company),)

live-demo: docker-check  ## Live site: the demo account and its analyses (pinned or not)
	$(LIVE) exec api python -m scripts.demo status

live-demo-pin: docker-check  ## Live site: keep finished analyses as demo examples: make live-demo-pin [ids="<uuid> ..."]
	$(LIVE) exec api python -m scripts.demo pin $(ids)

footprint: docker-check  ## RAM per container + image and volume sizes: make footprint [project=tenderscout]
	@sh scripts/footprint.sh $(or $(project),tenderscout)

images-check: docker-check  ## Fail if a built image contains a .env file or a key
	sh scripts/check_image.sh $(IMAGE_REPO):app-$(TAG) /app
	sh scripts/check_image.sh $(IMAGE_REPO):web-$(TAG) /web

images-push: images images-check  ## Build, check and push both images (docker login first)
	docker push $(IMAGE_REPO):app-$(TAG)
	docker push $(IMAGE_REPO):app-latest
	docker push $(IMAGE_REPO):web-$(TAG)
	docker push $(IMAGE_REPO):web-latest
	@echo "Server .env: APP_IMAGE=$(IMAGE_REPO):app-$(TAG) WEB_IMAGE=$(IMAGE_REPO):web-$(TAG)"
