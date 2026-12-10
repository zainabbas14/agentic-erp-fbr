.PHONY: up down logs migrate revision api-test api-lint web-lint lint test eval prod-config prod-build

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

# Score the WhatsApp order reader. Uses LLM_PROVIDER from the environment (default: rules).
# make eval SET=dev|holdout|all
eval:
	cd apps/api && uv run python -m app.ai.eval --set $${SET:-holdout} -v

# Production compose (see docs/deploy.md). Checks the file with your .env, or builds the
# production images locally.
prod-config:
	docker compose -f docker-compose.prod.yml config -q && echo "docker-compose.prod.yml OK"

prod-build:
	docker compose -f docker-compose.prod.yml build
