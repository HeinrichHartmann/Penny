## ADDED Requirements

### Requirement: Observable commit boundaries

The backend SHALL distinguish rejection before ledger publication from a
committed operation awaiting projection or classification. Tests SHALL inject
failures at those boundaries without replacing the persistence layer.

#### Scenario: Rejected input or failed staging

- **WHEN** a malformed CSV, invalid candidate rule or staging write error prevents publication
- **THEN** no new active entry, duplicate marker or partial financial change survives restart
- **AND** the previous working rules remain active

#### Scenario: Failure after publication

- **GIVEN** an earlier statement succeeded
- **WHEN** a later import commits but classification fails
- **THEN** the caller can identify the committed sequence and failed step, and the earlier import remains intact
- **AND** after correcting the cause, restart and repeated retries produce one copy without a second ledger entry for that import

### Requirement: Recoverable rebuild

A failed rebuild SHALL preserve the last complete projection and original
vault files. Penny SHALL NOT present a partial rebuild as current.

#### Scenario: Interruption before replacement

- **WHEN** replay fails midway or replacement of the staged database fails
- **THEN** the previous complete projection remains recoverable and the failure is reported
- **AND** after removing the fault a clean restart agrees with uninterrupted replay
