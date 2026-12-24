.PHONY: up down data seed compliance eval-retrieval golden api types web web-check e2e lint test test-unit check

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

compliance: ## Check the hospital's records against its SOP and save the results
	uv run python -m hospitalops.compliance check

eval-retrieval: ## Measure policy search on the labelled questions
	uv run python -m evals.retrieval

golden: ## Run the 10 golden questions on Groq (uses 10 to 30 of each model's 100 daily requests)
	uv run python -m evals.golden

api: ## Start the API and the built web screen on http://localhost:8000
	uv run uvicorn --factory hospitalops.api.app:create_app --port 8000

types: ## Regenerate the web screen's types after changing the API
	uv run python -m hospitalops.api.schema > web/openapi.json
	cd web && npm run types

web: ## Build the web screen into web/dist, where the API finds it
	cd web && npm ci && npm run build

web-check: ## Type-check, test and build the web screen
	cd web && npm ci && npm test && npm run build

e2e: ## The browser test; needs `make up`, `make seed` and `make web` first
	cd web && npx playwright install chromium && npm run e2e

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

test-unit: ## Tests that need no containers
	uv run pytest -m "not integration"

test: ## All tests; run `make up && make seed` first
	uv run pytest

check: lint test
