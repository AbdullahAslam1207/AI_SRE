# Developer commands. Run `make help` to list them.
# Recipes only call uv and docker, so they work whether make uses sh or cmd.exe.
# Commands that need DB settings load them from .env via `uv run --env-file .env`.

UV_ENV := uv run --env-file .env

.PHONY: help setup db-up db-down migrate test lint fmt worker demo

help:
	@echo "setup    install deps + git hooks, create .env if missing"
	@echo "db-up    start Postgres and wait until healthy"
	@echo "db-down  stop Postgres (data is kept in the volume)"
	@echo "migrate  apply database migrations"
	@echo "test     run the test suite (needs db-up)"
	@echo "lint     ruff + mypy"
	@echo "fmt      auto-format and auto-fix lint issues"
	@echo "worker   run a workflow worker (Ctrl+C to stop)"
	@echo "demo     start the 5-step demo workflow (prints its run id)"

setup:
	uv sync
	uv run pre-commit install
ifeq ($(wildcard .env),)
	uv run python -c "import shutil; shutil.copyfile('.env.example', '.env')"
	@echo "Created .env from .env.example - edit it to change passwords."
endif

db-up:
	docker compose up -d --wait

db-down:
	docker compose down

migrate:
	$(UV_ENV) alembic upgrade head

test:
	$(UV_ENV) pytest

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

fmt:
	uv run ruff format .
	uv run ruff check --fix .

worker:
	$(UV_ENV) aisre worker

demo:
	$(UV_ENV) aisre demo
