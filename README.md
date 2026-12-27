# Astra Analyzer

Upload bank statement PDFs, get categorized transactions and an analysis as JSON.
Everything runs on this computer; nothing is sent elsewhere.

    make dev     # start, then open http://127.0.0.1:5173
    make test    # run the tests

Synthetic statements to try: `cd backend && uv run python -m scripts.generate_statements`
(written to `backend/data/samples`).

- Category rules: `backend/config/categories.toml`
- Bank detection: `backend/config/banks.toml`
- Target JSON structure: `docs/reference/crif_aa_analytics_json_shape.txt`
- Not produced yet: `score`, `statisticalAnalysis`, `fraudIndicators`
