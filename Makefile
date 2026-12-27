.PHONY: dev check-ports api web install seed test lint
dev: check-ports install seed ## Run everything: open http://127.0.0.1:5173
	@$(MAKE) -j2 api web
check-ports:
	@if lsof -tiTCP:8000 -sTCP:LISTEN >/dev/null || lsof -tiTCP:5173 -sTCP:LISTEN >/dev/null; then \
		echo "Port 8000 or 5173 is already in use, so Astra Analyzer is probably running already."; \
		echo "Open http://127.0.0.1:5173 - or stop the other copy first, then run make dev again."; \
		exit 1; \
	fi
api:
	cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --reload --reload-dir app
web:
	cd frontend && npm run dev
share: install ## One program for other people on this network: http://<this Mac>:8080
	cd frontend && npm run build
	cd backend && STATEMENTLENS_DATA_DIR=data/testers STATEMENTLENS_WEB_DIR=../frontend/dist \
		STATEMENTLENS_ALLOWED_HOSTS='["*"]' caffeinate -i uv run uvicorn app.main:app \
		--host 0.0.0.0 --port 8080 --no-access-log
install:
	cd backend && uv sync -q
	cd frontend && npm install --silent
seed: ## Load data/fip_registry.csv into the database (safe to repeat)
	cd backend && uv run python -m scripts.seed_institutions
test:
	cd backend && uv run pytest -q
lint:
	cd backend && uv run ruff check . && uv run mypy app scripts
	cd frontend && npx tsc --noEmit
