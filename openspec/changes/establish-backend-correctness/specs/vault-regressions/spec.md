## ADDED Requirements

### Requirement: Independent outcomes for fixed vault histories

Regression tests SHALL assert explicit business results before replay and then
check replay equivalence. They SHALL exercise the production write paths.

#### Scenario: Overlapping statements

- **GIVEN** statement A contains rows X and Y, and B contains Y and Z for the same account
- **WHEN** both are imported and A is disabled
- **THEN** only Y and Z remain, each once, before and after restart
- **AND** re-enabling A restores X, Y and Z exactly once

#### Scenario: Duplicate retry

- **WHEN** the same statement is submitted twice, then submitted again after rebuild
- **THEN** both retries identify the original import without new entries or financial changes

#### Scenario: Removing an earlier account source

- **GIVEN** A and B were imported in that order, B was renamed and given a snapshot, and a manual account was created
- **WHEN** A is disabled and the vault rebuilt
- **THEN** B retains its name and snapshot and the manual account remains distinct
- **AND** hiding B and restoring A leaves only B hidden after replay

#### Scenario: Copied archive

- **GIVEN** two successive rule versions assign different categories to the same row
- **WHEN** an archive copy gives the older version a newer modification time and starts with an empty database
- **THEN** the later ledger version's category and report totals match the original
