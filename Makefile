.PHONY: up down lint typecheck test migrate

up:
	docker compose up -d

down:
	docker compose down

lint:
	uv run ruff check app tests
	uv run ruff format --check app tests

typecheck:
	uv run mypy app tests

test:
	uv run pytest -v

migrate:
	uv run alembic upgrade head
