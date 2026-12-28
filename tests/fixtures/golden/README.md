# Golden dataset

Two synthetic banks over January and February 2026. Expected cents live in
`expected.json` and were calculated by hand from the table below. Never regenerate
them from Penny output.

* Account A: comdirect 1000000001. Statements `umsaetze_..._20260131-1200.csv`
  (Jan) and `..._20260215-1200.csv` (28 Jan to 14 Feb). They overlap on a06 and a07.
* Account B: sparkasse 20000002. Statements for January and 30 Jan to 25 Feb,
  overlapping on b04.
* `rules.py` classifies by payee/memo and links transfers (opposite amounts, different
  accounts, within three days). a06 (-5000, 28 Jan) pairs with b03 (+5000, 29 Jan).
* `balances.tsv` holds an opening and a closing anchor per account.

## Rows (cents)

| id | acct | date | cents | category |
|----|------|------|-------|----------|
| a01 | A | 01-03 | +250000 | income/salary |
| a02 | A | 01-05 | -90000 | housing/rent |
| a03 | A | 01-10 | -4500 | food/groceries |
| a04 | A | 01-17 | -3200 | food/groceries |
| a05 | A | 01-20 | -1500 | uncategorized |
| a06 | A | 01-28 | -5000 | transfer/internal |
| a07 | A | 01-31 | -4500 | food/groceries (same payee and amount as a03; distinct date and reference) |
| a08 | A | 02-01 | -3000 | fitness/gym |
| a09 | A | 02-03 | +250000 | income/salary |
| a10 | A | 02-05 | -90000 | housing/rent |
| a11 | A | 02-07 | +1200 | food/groceries (refund) |
| a12 | A | 02-14 | -2000 | uncategorized |
| b01 | B | 01-02 | +80000 | income/freelance |
| b02 | B | 01-12 | -2999 | utilities/phone |
| b03 | B | 01-29 | +5000 | transfer/internal |
| b04 | B | 01-30 | -7500 | insurance/general |
| b05 | B | 02-12 | -2999 | utilities/phone (repeat of b02, other month) |
| b06 | B | 02-20 | +60000 | income/freelance |
| b07 | B | 02-25 | -999 | uncategorized |

## Derivations

* January, both accounts, raw: income 250000+80000+5000 = 335000 (3 rows); expenses
  -(90000+4500+3200+1500+5000+4500) -(2999+7500) = -108700 -10499 = -119199 (8 rows);
  net 215801.
* January neutralized: the transfer pair nets to zero and disappears, so income
  330000 (2), expenses -114199 (7), net unchanged at 215801.
* February both: income 250000+1200+60000 = 311200 (3); expenses
  -(3000+90000+2000) -(2999+999) = -98998 (5); net 212202. No transfers.
* January + February: 215801 + 212202 = 428003. Boundary rows a07 (31 Jan) and
  a08 (1 Feb) each belong to exactly one month.
* Single-account scope: with only A selected, a06 has no counterpart in scope, so
  neutralization keeps it: A net 141300 raw and neutralized. B alone: 74501.
* Pivot, January neutralized expenses: rent 90000, groceries 12200
  (4500+3200+4500), insurance 7500, phone 2999, uncategorized 1500 = 114199.
  February income also lists food 1200: the refund is income, not a negative expense.
* Balances A: opening 100000 on 2025-12-31 plus all A movements to 14 Feb
  (141300+156200 = 297500) projects 397500. The recorded closing is 397450, so the
  discrepancy is 50 cents. B: 50000 + 74501 + 56002 = 180503, recorded 180503, no gap.
