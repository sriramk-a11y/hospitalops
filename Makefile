.PHONY: up down data seed lint test test-unit check

up: ## Start Postgres and Jaeger and wait until Postgres is ready
	docker compose up -d --wait

down: ## Stop the containers; the database volume is kept
	docker compose down

data: ## Write the synthetic CSV files to data/generated
	uv run python -m data.generator

seed: data ## Apply migrations and load the synthetic data
	uv run python -m hospitalops.db migrate
	uv run python -m hospitalops.db load

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

test-unit: ## Tests that need no containers
	uv run pytest -m "not integration"

test: ## All tests; run `make up && make seed` first
	uv run pytest

check: lint test
