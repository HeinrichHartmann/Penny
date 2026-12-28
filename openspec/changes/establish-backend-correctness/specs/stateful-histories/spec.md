## ADDED Requirements

### Requirement: Model-based operation histories

The backend suite SHALL use a Hypothesis state machine with isolated storage
per example, legal operation preconditions and a small independent model of
expected ownership, visibility, enabled sources and signed amounts.

#### Scenario: Generated history

- **WHEN** the generator combines imports, duplicate submissions, toggles, renames, hides, balance records, rule changes and explicit rebuilds
- **THEN** each transition agrees with the model and an independent replay of the current archive
- **AND** checking replay does not replace the incremental state used by the next operation

### Requirement: Reproducible bounded execution

The suite SHALL run a bounded profile under normal pytest and provide an
opt-in extended profile and documented failure reproduction command.

#### Scenario: Shrinking a failure

- **WHEN** a generated sequence exposes a discrepancy
- **THEN** the runner reports a reduced operation history and sufficient information to reproduce the assertion on fresh storage
- **AND** the reduced case can be retained as a deterministic regression without relying on a local Hypothesis cache
