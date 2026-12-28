# Penny UI gallery

These are the Playwright visual baselines. Open a screenshot at full size to
check alignment, contrast, truncation and the relative weight of controls.
All amounts and accounts come from the demo vault.

| First use | Import history |
| --- | --- |
| [![Empty vault](import-empty.png)](import-empty.png) | [![After importing demo files](import.png)](import.png) |
| **Accounts** | **Transactions** |
| [![Accounts](accounts.png)](accounts.png) | [![Transactions](transactions.png)](transactions.png) |
| **Spending** | **Cash flow** |
| [![Expense report](report-expense.png)](report-expense.png) | [![Cash flow](report-cashflow.png)](report-cashflow.png) |
| **Balances** | **Rules** |
| [![Balance](balance.png)](balance.png) | [![Rules](rules.png)](rules.png) |
| **Settings** | **Income** |
| [![Settings](settings.png)](settings.png) | [![Income](report-income.png)](report-income.png) |
| **Breakout** | **Activity** |
| [![Breakout](report-breakout.png)](report-breakout.png) | [![Activity](report-activity.png)](report-activity.png) |
| **Activity breakout** | **Text report** |
| [![Activity breakout](report-heatmap.png)](report-heatmap.png) | [![Text report](report-text.png)](report-text.png) |

## Narrow viewport

| Import | Transactions | Report |
| --- | --- | --- |
| [![Import](import-narrow.png)](import-narrow.png) | [![Transactions](transactions-narrow.png)](transactions-narrow.png) | [![Report](report-narrow.png)](report-narrow.png) |

[Spending chart below the fold](chart-narrow.png)

## Visual review

From the repository root in the [development environment](../../tests/ui/README.md):

1. Run `npm run gallery` to build Penny and compare against the checked-in
   PNGs without changing them. On failure, open the expected, actual and diff
   images linked in Playwright's output.
2. For intentional changes, run `npm run gallery:update`. Review the image
   diff before committing. Run `npm run gallery` again to check repeatability.

The gallery uses Chromium at 1440 × 960 and 390 × 844, with a fresh local
server, isolated home and demo vault. Compare on the same platform with
the same installed fonts. Font rendering can differ across operating systems.
The regular browser journey runs separately with `npm run test:ui`.
