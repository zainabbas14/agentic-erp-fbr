.PHONY: up down logs migrate revision api-test api-lint web-lint lint test

up:
	@test -f .env || cp .env.example .env
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f api web

migrate:
	docker compose exec api alembic upgrade head

revision:
	docker compose exec api alembic revision -m "$(m)"

api-test:
	cd apps/api && uv run pytest

api-lint:
	cd apps/api && uv run ruff check . && uv run ruff format --check . && uv run mypy app fbr_mock

web-lint:
	cd apps/web && npm run lint && npm run typecheck

lint: api-lint web-lint

test: api-test
