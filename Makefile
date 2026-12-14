.PHONY: install test lint format chat serve docker deploy seed

PY := .venv/bin

install:
	python3 -m venv .venv
	$(PY)/pip install -U pip
	$(PY)/pip install -e ".[dev,groq]"

test:
	$(PY)/pytest

lint:
	$(PY)/ruff check .
	$(PY)/ruff format --check .

format:
	$(PY)/ruff format .
	$(PY)/ruff check . --fix

chat:            ## interactive terminal chat (CUSTOMER=C-1002 make chat)
	$(PY)/support-agent --customer $${CUSTOMER:-C-1001}

serve:           ## API on http://localhost:8080 (docs at /docs)
	$(PY)/uvicorn support_agent.api.app:create_app --factory --reload --port 8080

docker:
	docker compose up --build

deploy:          ## first time: `sam deploy --guided`
	sam build && sam deploy

seed:            ## load demo data into the deployed table (TABLE=ai-support-agent-prod)
	$(PY)/python -m scripts.create_table --seed-only --table $${TABLE:-ai-support-agent-prod}
