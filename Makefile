.PHONY: up down data seed eval-retrieval golden api web web-check e2e lint test test-unit check

up: ## Start Postgres and Jaeger and wait until Postgres is ready
	docker compose up -d --wait

down: ## Stop the containers; the database volume is kept
	docker compose down

data: ## Write the synthetic CSV files to data/generated
	uv run python -m data.generator

seed: data ## Apply migrations and load the synthetic data
	uv run python -m hospitalops.db migrate
	uv run python -m hospitalops.db load
	uv run python -m hospitalops.knowledge

eval-retrieval: ## Measure policy search on the labelled questions
	uv run python -m evals.retrieval

golden: ## Run the 10 golden questions on Groq (uses 10 to 30 of each model's 100 daily requests)
	uv run python -m evals.golden

api: ## Start the API and the built web screen on http://localhost:8000
	uv run uvicorn --factory hospitalops.api.app:create_app --port 8000

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

test-unit: ## Tests that need no containers
	uv run pytest -m "not integration"

test: ## All tests; run `make up && make seed` first
	uv run pytest

check: lint test
