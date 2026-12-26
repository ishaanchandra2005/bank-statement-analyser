# Corpus progress

One line per change. Numbers are counts of transactions unless stated.

## Baseline (27 Dec 2026, commit 6cb1ee5)

- Tests 154 passed; lint clean.
- Pdf Analytics set (13 cases with PDFs, Transactions sheet only): ours 14,255, Orchestrator 14,356;
  date+amount 14,255; +balance 14,255; +narration 13,962.
- Account Aggregator set (100 applicants, 148 accounts): 223,480 on both sides;
  date+amount+balance 223,333; +narration 223,316; category 216,359; 136 accounts fully the same.
  The older comparison.csv had 223,472 for date+amount+balance, so 139 rows got worse since then.

## Changes

- Phase 1: downloader is resumable with a manifest; PDF passwords moved out of file names into
  data/s3_passwords.json.
- Fix 1 (Union Bank, layout d583e9a8, BALANCE_BREAKS): boxes drawn around every other row are
  shading, not a grid; such pages are now read by word position. Also: a narration line carried
  from the page before no longer makes the page look "centred".
- Fix 2 (Union Bank, layout dc64c3ef, DROPPED_ROWS): a row of printed totals is not a lost
  transaction. Also: an empty grid cell no longer crashes the reader.
- Fix 3 (Union Bank, layout 8f4d094d, NO_TABLE): a date wrapped after its separator ("12-03-" above
  "2026") is read.
- Fix 4 (same layout, BALANCE_BREAKS): amounts printed with fewer than two decimals are taken
  from the balances when these show the amount to the paisa.
