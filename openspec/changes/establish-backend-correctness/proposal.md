## Why

The same vault can report different finances before and after restart. Disabling
an import currently removes anchors but leaves transactions, account mutations
refer to generated row IDs, and file modification times can change active rules.
The [design review](../../../docs/2026-12-28-review.md) identifies these as
priority correctness risks.

## What Changes

- Compare real SQLite projections with replay and independently expected outcomes.
- Reproduce incorrect histories before fixing import toggles, account references,
  duplicate detection and rules selection.
- Reconcile reports against a synthetic financial history with known answers.
- Specify recovery at each durable write boundary and generate operation sequences
  that exercise combinations beyond the fixed examples.

## Capabilities

### New Capabilities

- `replay-equivalence`: Logical financial snapshots and replay comparisons.
- `vault-regressions`: Fixed histories with explicit business outcomes.
- `deterministic-projection`: Consistent live, restarted and restored vaults.
- `financial-reconciliation`: Independent financial totals across query surfaces.
- `vault-recovery`: Observable outcomes and safe retries after failures.
- `stateful-histories`: Bounded, reproducible generated histories.

### Modified Capabilities

None. These are Penny's first OpenSpec specifications.

## Impact

Backend only: `src/penny/vault/`, account and transaction storage, rules,
import API and CLI boundaries, reporting queries, and pytest fixtures. Add
Hypothesis only to development dependencies during phase 6. Preserve existing
vaults and public identifiers. No frontend work, production data, new bank
formats, or coverage percentage targets.
