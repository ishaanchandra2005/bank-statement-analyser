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

## Signing in  

Everyone signs in with a work email, a password and a picture code. Five wrong passwords lock
an account for 30 minutes.
       
- **Super Admin**: exactly one, made on the first start as `superadmin@finvesco.com` (or
  `STATEMENTLENS_SUPER_ADMIN_EMAIL`). Its first password is written to
  `backend/data/first_login.txt`, which only you can read, unless
  `STATEMENTLENS_SUPER_ADMIN_PASSWORD` is set. Adds Admins, sets their passwords, deactivates them.
- **Admin**: uploads statements, opens reports and downloads; cannot manage users.

The picture on the sign-in page is `frontend/public/login.jpg`; without the file a plain
background is shown. Where the site is served over HTTPS, set `STATEMENTLENS_SECURE_COOKIES=true`.

