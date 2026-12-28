## ADDED Requirements

### Requirement: Consistent history changes

Penny SHALL acknowledge a successful enablement change only when transactions,
balances, transfer groups, classifications and reports match a clean replay.

#### Scenario: Disable and restore an import

- **WHEN** an import is disabled through the API
- **THEN** its exclusive rows and anchors disappear immediately and overlapping data remains
- **AND** restoring it recovers the original amounts and groups without duplicate rows

#### Scenario: Reconstructed duplicate index

- **WHEN** the CLI rebuilds a vault containing enabled imports
- **THEN** reimporting an identical file is still recognized as a duplicate of its original sequence

### Requirement: Durable account references

Penny SHALL preserve account references across history edits, including for
legacy numeric mutations, without relying on the order of enabled imports.

#### Scenario: Account temporarily absent

- **WHEN** an account's only source is disabled and another account remains
- **THEN** no rename, visibility change or balance snapshot transfers to the remaining account
- **AND** the original mutations apply again when the source returns

#### Scenario: Ambiguous legacy reference

- **WHEN** a legacy mutation cannot be mapped unambiguously
- **THEN** the operation reports the affected sequence without assigning the mutation to a guessed account or overwriting the last good state

### Requirement: Ordered rules activation

Penny SHALL select the latest enabled rules entry by numeric ledger sequence,
independently of file timestamps and unreferenced files.

#### Scenario: Restored rules files

- **WHEN** a copied vault contains reordered timestamps and an unreferenced candidate
- **THEN** startup and explicit rebuild apply the same recorded rules as the original

#### Scenario: Initial and missing rules

- **WHEN** no rules update has been recorded
- **THEN** the initial default rules are available
- **BUT** a missing explicitly active snapshot produces a clear error rather than silently substituting defaults
