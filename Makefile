# MandiMind task runner. Recipes avoid shell-specific syntax so they run under Git Bash, cmd
# (GNU make on Windows) and Linux CI alike. See docs/adr/0006-task-runner.md.

.DEFAULT_GOAL := help

UV      ?= uv
NPM     ?= npm
COMPOSE ?= docker compose
WEB     := apps/web
OPENAPI := $(WEB)/src/lib/schemas/openapi.json

PY_PACKAGES := -p mandimind.common -p mandimind.ingest -p mandimind.features -p mandimind.models \
               -p mandimind.agent -p mandimind.decision -p mandimind.eval -p mandimind.api \
               -p mandimind.pipelines
PY_EXTRA    := packages/common/tests packages/ingest/tests packages/features/tests apps/api/tests \
               pipelines/tests apps/api/migrations

.PHONY: help install dev down logs ps migrate api web lint format typecheck test e2e \
        screenshots openapi openapi-check check backfill refresh fetch-history select-mandis

help:
	@echo "make install        install Python (uv) and web (npm) dependencies"
	@echo "make dev            build and start db, api, web, mlflow, prefect, worker"
	@echo "make down | logs | ps"
	@echo "make migrate        apply database migrations against MM_DATABASE_URL"
	@echo "make api | web      run the API or the web app locally with reload"
	@echo "make check          lint, type-check, test, and check the OpenAPI contract"
	@echo "make e2e            build the web app and run Playwright"
	@echo "make screenshots    run Playwright and save screenshots to docs/screenshots/m0"
	@echo "make format         auto-format and auto-fix lint"
	@echo ""
	@echo "Data (Milestone 1; see docs/modules/ingest.md):"
	@echo "make fetch-history  download raw history into data/raw (network; resumable, run again to continue)"
	@echo "make backfill       rebuild data/interim and data/processed from cached raw files (offline)"
	@echo "make refresh        fetch the recent, still-revisable window of every source, then rebuild"
	@echo "make select-mandis  re-choose the forecast mandis -> config/mandis.json (review the diff)"

install:
	$(UV) sync --all-packages --all-extras
	$(NPM) --prefix $(WEB) ci

# ------------------------------------------------------------------ stack
dev:
	$(COMPOSE) up --build --detach --wait
	$(COMPOSE) ps

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs --follow --tail 100

ps:
	$(COMPOSE) ps

migrate:
	$(UV) run alembic -c apps/api/alembic.ini upgrade head

api:
	$(UV) run uvicorn --factory mandimind.api.main:create_app --reload --port 8000

web:
	$(NPM) --prefix $(WEB) run dev

# ------------------------------------------------------------------ quality
lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(NPM) --prefix $(WEB) run lint

format:
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

typecheck:
	$(UV) run mypy $(PY_PACKAGES)
	$(UV) run mypy $(PY_EXTRA)
	$(NPM) --prefix $(WEB) run typecheck

test:
	$(UV) run pytest
	$(NPM) --prefix $(WEB) run test

openapi:
	$(UV) run python -m mandimind.api.openapi $(OPENAPI)

openapi-check: openapi
	git diff --exit-code -- $(OPENAPI)

check: lint typecheck test openapi-check

e2e:
	$(NPM) --prefix $(WEB) run build
	$(NPM) --prefix $(WEB) run e2e

screenshots: export MM_SCREENSHOT_DIR := $(CURDIR)/docs/screenshots/m0
screenshots: e2e

# ------------------------------------------------------------------ data
DATA := $(UV) run python -m mandimind.pipelines.data_flows

fetch-history:
	$(DATA) fetch-history

backfill:
	$(DATA) backfill

refresh:
	$(DATA) refresh

select-mandis:
	$(DATA) select-mandis
