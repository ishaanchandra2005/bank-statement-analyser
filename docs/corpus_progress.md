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
- Fix 5 (layout a7a819a3, NO_TABLE): headings whose space is lost ("RunningBalance") are known.
- Fix 6 (layout 1277eb39, NO_TABLE): dates with a full month name against the day ("March12, 2026").
- Fix 7 (Union Bank, layout 373a6987, BALANCE_BREAKS + PRINTED_CLOSING_DIFFERS; pages printed
  from the bank's site): a row printed just outside the grid, a row cut in two by the page end,
  and a page whose grid lacks the lines of the first or of an empty column are read with the grid.
  A row whose date is lost at the page end is kept when its balance follows from the row before;
  if its two neighbours have different dates the file is marked DATE_NOT_PRINTED.
- Fix 4 narrowed: amounts are taken from the balances only where the statement prints every
  amount rounded the same way (17 Account Aggregator rows had got worse; they are back).
- Check after fixes 3-7: tests 188 pass; Pdf Analytics set unchanged (79.76% of all cells,
  Transactions 82.82%); Account Aggregator set 223,472 of 223,480 rows on date+amount+balance
  (the 8 are as before); 251 sample files: 17 more VERIFIED, none that was VERIFIED got worse.
- Fix 8 (UNKNOWN_BANK, about 150 files): 15 banks added to config/banks.toml by their IFSC code (City Union, Karnataka, DBS, Tamilnad Mercantile, DCB, Airtel Payments, Maharashtra and others).
