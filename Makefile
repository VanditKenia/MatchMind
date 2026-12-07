.PHONY: install seed api ui test cov lint eval eval-rules eval-extract eval-agent
install:
	pip install -r requirements-dev.txt
seed:
	python -m scripts.build_seed
	python -m scripts.fetch_sroie
api:
	uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
ui:
	streamlit run ui/Home.py
test:
	pytest -q
cov:
	pytest -q --cov=core --cov-report=term-missing --cov-fail-under=80
lint:
	ruff check . && black --check . && mypy core
eval:
	python -m eval.run_eval
eval-rules:
	python -m eval.run_rules
eval-extract:
	python -m eval.run_extract
eval-agent:
	python -m eval.run_agent
