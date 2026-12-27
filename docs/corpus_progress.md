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
- Fix 9 (City Union 7bc22aab, DROPPED_ROWS): a "TOTAL" row of the table is not a dropped row;
  its totals, and those of a row that has both a withdrawal and a deposit, are checked.
- Fix 10 (IndusInd 2027b357, NO_TABLE): a wrapped date cut in two by the end of a page is joined.
- Fix 11 (Canara 75a57428, BALANCE_BREAKS): a minus amount in the withdrawals column is money
  coming back.
- Fix 12 (NO_HEADING): headings "Withdrawl", "Withdrwal", "(Dr)", "(Cr)", "NetBalance" are known.
- Fix 13 (Federal, SBI, Central Bank; one break per file): several statements of one account in
  a file; the balance is not expected to run on from one into the next.
- Fix 14 (IDFC d7ad7551, Bandhan 1277eb39, Axis a23b018b): an amount below one rupee printed
  without its zero (".35") was read as 35 rupees.
- Fix 15 (Kotak 5ec19975): an overdrawn balance printed without a sign is negative, when the
  balance before and the row after both show it. The Account Aggregator set has 86 such rows
  in 17 cases; Orchestrator shows them without the sign (ORCHESTRATOR_ERROR, BALANCE_ARITHMETIC).
- Fix 16 (25b50f1b PRINTED_OPENING_DIFFERS; DCB a3a4c924 PRINTED_CLOSING_DIFFERS): "Dr" before
  "Count" is the next label, not a sign; a closing balance that contradicts the statement's own
  opening balance and totals is not held against the rows.
- Fix 17 (layout 0e3fae61, NO_TABLE): rows in boxes without column lines are read by the columns
  of the heading.
- Fix 18 (Bank of Baroda / Karnataka 22f06fb4): rows above a heading that is repeated in the
  middle of a page were lost without notice (one file: 69 rows read, 97 printed). Kept now.
- Fix 19 (Canara 47be286f): a number that strays into the other amount column is not the amount.
- Fix 20 (Yes Bank 21cf632a): boxes of different heights around each text are not a grid
  (66 rows read of 272); such pages are read by word position.
- Fix 21 (IDBI 3779445d): amount columns are taken from where the amounts end, when the heading
  stands elsewhere.
- Fix 22: 12 more banks in config/banks.toml (Equitas and other small finance banks, RBL, ...).
- Also: rows printed in another order than they were made are recognised (kept as printed);
  scripts.export_reports writes our Excel report for every readable file.
- Check after fixes 9-22: tests 203 pass; Pdf Analytics set unchanged (79.76% of 176,641 cells);
  Account Aggregator set 223,386 rows the same + 86 proven sign differences = 223,472 as before.
- Fix 23 (Bank of India 28cf490b/038935b4, 39-175 breaks): a line about the account that holds
  dates and amounts ("Date : ... Balance : ...") was taken for the table's heading; a ruled
  line is not narration; a balance wrapped to the start of the next line goes back to its row.
- Fix 24 (Bank of India, one file): balance brought forward differs from the one carried forward
  on the page before = pages missing; the rows after are checked from the brought-forward figure.
- Fix 25: an amount printed in the other column goes the way the balance moves, when the rows
  around it add up (9 rows in the Account Aggregator set: ORCHESTRATOR_ERROR, BALANCE_ARITHMETIC).
- Fix 26 (ICICI 56f11e9e): up to 30 rows of one day printed newest first are recognised.
- Fix 27 (Indian Overseas Bank 66598a20, 7+ files with no rows): amounts printed a line below
  the date belong to that row.
- Fix 28 (14 files, NO_HEADING): a table printed without any heading is read by its dates and
  balances; the balance brought forward, or the printed opening balance, gives the first row
  its direction.
- Fix 29: a note in a drawn table with empty amount cells, and a line with the date and time of
  printing, are not rows that were lost. A statement with no transactions is UNVERIFIABLE.
- Check after fixes 23-29: tests 211 pass; Pdf Analytics set unchanged (79.76% of 176,641);
  Account Aggregator set 223,377 the same + 86 + 9 proven differences = 223,472 as before.
- Full run 3 (code of fixes 1-29): 2,144 VERIFIED, 176 NEEDS_FIX, 104 UNKNOWN_BANK, 51 NO_TABLE of
  2,932 files (copies included).
- Fix 30 (IndusInd 2027b357, 24 files with no rows): dates printed year first with slashes.
- Fix 31 (DBS 27877755, 31 files; headless Union Bank): the bank's name or IFSC on a page before
  the first table is used. Three co-operative banks added by IFSC (GABK, APMC, TNSC).
- Fix 32 (Union Bank 7c7ce07e): an amount printed over a long narration is found by the balance.
  Tamilnad Mercantile 837d0da1: amounts printed without their zeros ("500"), the same way.
- Fix 33 (Bandhan 1277eb39): stray narration characters in the amount cell are not the amount.
- Fix 34 (Airtel a6d862e2, Indian Bank 7fba1644, Central Bank 894d98f7): rows of zeros, notes
  beside an unmoved balance, a first line that only gives the starting balance, a line of totals
  under the table, and a print stamp are not lost rows.
- Fix 35 (Indian Bank): one printed balance that is not of the series, or a payment taken back
  at once, is not a break when the balances around it prove every amount (counted per file).
- Fix 36: rows under the heading of another table are skipped; rows of an earlier period after
  later ones begin another statement; a crash in the address reader is gone.
- Check after fixes 30-36: tests 220 pass; of the 358 open files of run 3, 115 more are VERIFIED
  and none that was VERIFIED got worse; both compare sets unchanged (79.76%; 223,377 + 86 + 9).
- Final run 1 (code of fixes 1-36): 2,266 VERIFIED, 120 NEEDS_FIX, 67 UNKNOWN_BANK, 24 NO_TABLE of
  2,932. Two files that were VERIFIED had got worse (a statement marker lost behind another
  table): fixed, with a test.
- Fix 37: dates marked as text ('12/Mar/2026, two files of 111 and 55 pages with no rows) and
  month-first dates without a comma (Mar 12 2026) are read; the first amount of a Tamilnad
  Mercantile statement is found from the printed opening balance.
- Check after fix 37: tests 221 pass; both compare sets unchanged.
- Final runs (2026-12-27/28): runs 2 and 3 on the code of fix 37 were identical for all 2,932
  files. A control character in a narration then stopped one Excel report: such characters are
  dropped when a page is read (one file's account text changed, nothing else). Runs 4 and 5 on
  that code, with 1,500 seconds per file, were identical: of 2,776 different files 2,149
  VERIFIED (1,231 before), 108 NEEDS_FIX (641), 67 UNKNOWN_BANK (242), 15 NO_TABLE (213),
  0 CRASH (16), 0 TIMEOUT (2). 298 scanned, 65 not downloadable, 31 without a password.
- Orchestrator results: account numbers are masked in its Excel files, so only byte-identical
  PDFs are linked: 4 files. Their 3,337 transactions all agree by date, amount and balance.
- Our Excel report is written for each of the 2,325 files with rows: data/reports/<file id>.xlsx.
  Report: data/corpus_report.xlsx. Files without a result, to fetch: data/corpus/no_result.csv.
- Fixes after the final runs (per-file reruns; a full run over all files is still owed): large
  print without a heading, a debit/credit column split by the balances, value dates in brackets,
  ".5" amounts, a row printed away from its place, a row printed again on the next page, figures
  of a narration in the amount cell, totals off by a paisa, dates that are not printed (now
  VERIFIED with a note).
- Orchestrator's request IDs, kept by the database, link 714 S3 files to 590 Pdf Analytics
  requests (data/orchestrator_pdf). 562 results downloaded, 561 linked with all their statements,
  555 compared; 104 requests (20% of customers) are kept out of all tuning and training.
- Against those results: 74.99% of 8.5 million cells the same before, 79.54% after (kept-out
  requests 73.04% -> 73.83%, the others 75.39% -> 80.73%). The 13 cases of pdf_analytics_check
  79.76% -> 79.91%; the Account Aggregator check unchanged (223,377 + 86 + 9 of 223,480).
  Changes: account numbers printed apart from their label, the heading "NARATION", a heading
  printed as "Instr   No", rows printed on two lines, counterparty and payment-mode rules, and
  categories retrained on 665,775 rows. Transaction IDs are random and can never be the same.
- Second round against the 555 linked requests: 79.54% -> 79.99% of cells (kept-out requests
  73.83% -> 74.23%; their Counter Party column 66.4% -> 71.8%). No request's dates, amounts
  or balances changed; the 13 cases stay at 79.91% and the Account Aggregator check is unchanged.
  Holder name the same as Orchestrator's in 415 of 515 single-file requests (275 before),
  address in 205 (96 before): names beside the account number, under "Name & Address", under
  a column heading or the title; the address keeps the name printed above it.
  Also: narrations that begin on the line above their date, counterparty formats, short bank
  names of 20 banks, soft indicators of several accounts side by side, ATM charges.
- Score: two fixed rules found in 750 results and applied: no score for 61 days or fewer, and
  the risk areas begin at 646, 662, 685 and 706. The score itself is a model over 20 measures
  (Orchestrator's own factor list); it could not be rebuilt as a rule and stays an estimate.
- Full run on the final code (final7), against the last full run: 2,313 VERIFIED (2,279), 77
  NEEDS_FIX (112); 34 files newly verified and none that was verified fails. It found two
  faults, both fixed: paise printed apart from the rupees ("1,234 .56") were taken for the whole
  amount, and a printed total of a long statement that drifts by rounding was held to the paisa.
