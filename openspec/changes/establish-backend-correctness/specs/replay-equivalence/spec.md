## ADDED Requirements

### Requirement: Logical financial state comparison

The backend test harness SHALL capture logical state without modifying it,
using a temporary vault and real file-backed SQLite. It SHALL compare account
identity, metadata, visibility, transaction fingerprints and multiplicity,
classifications, transfer membership, snapshots, projected balances and report
totals. It SHALL ignore incidental execution timestamps and result ordering.

#### Scenario: Repeated replay

- **GIVEN** a populated two-account history with a transfer, classification and balance snapshot
- **WHEN** the harness captures the live projection and rebuilds twice from the same vault
- **THEN** each rebuilt snapshot equals the original at identical query scopes
- **AND** no operation reads or writes the user's vault

#### Scenario: Meaningful drift

- **WHEN** one account's expected balance is changed by one cent in a captured copy
- **THEN** comparison fails with the account, field and both values
- **AND** changing only row order or execution timestamps does not fail comparison
