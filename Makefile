.PHONY: install seed api ui test lint eval eval-rules eval-extract eval-agent
install:
	pip install -r requirements.txt
seed:
	python -m scripts.build_seed
api:
	uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
ui:
	streamlit run ui/Home.py
test:
	pytest -q
lint:
	ruff check . && black --check . && mypy core
eval:
	python eval/run_eval.py
eval-rules:
	python -m eval.run_rules
eval-extract:
	python -m eval.run_extract
eval-agent:
	python -m eval.run_agent
