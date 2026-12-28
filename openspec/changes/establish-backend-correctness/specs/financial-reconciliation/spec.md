## ADDED Requirements

### Requirement: Independently calculated financial expectations

Tests SHALL use synthetic two-bank statements spanning at least two months,
with hand-calculated expected results in integer cents, not output captured
from Penny. Include overlapping exports, distinguishable repeated payments,
refunds, uncategorized items, paired transfers and a deliberate balance gap.

#### Scenario: Filtered totals

- **WHEN** the same account, date, category, search and neutralization scope is applied across endpoints
- **THEN** all matching signed transactions sum to net cash flow and income plus signed expenses equals that net
- **AND** non-overlapping pivot categories reconcile to the corresponding income or expense total
- **AND** adjacent calendar months sum to the combined period without double-counting boundary dates

#### Scenario: Transfer scope

- **GIVEN** a matched transfer of 5000 cents from A to B in the selected period
- **WHEN** both accounts are selected
- **THEN** neutralizing the pair removes equal inflow and outflow without changing net cash flow
- **AND** the raw A-only movement is -5000 cents and the raw B-only movement is +5000 cents
- **AND** the fixture documents and asserts the single-account neutralized result separately

#### Scenario: Reconciliation against an anchor

- **GIVEN** a 10000-cent opening balance, subsequent raw movements of +3000 and -1250, and a recorded closing balance of 11700
- **WHEN** the period is reconciled
- **THEN** the projected closing balance is 11750 cents and the discrepancy magnitude is 50 cents
- **AND** report neutralization does not change the raw account calculation
