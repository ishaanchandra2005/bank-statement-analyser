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
