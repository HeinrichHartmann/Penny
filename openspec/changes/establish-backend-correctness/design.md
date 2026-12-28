## Context

Follow [Penny's testing strategy](../../../tests/TEST_STRATEGY.md). Use
`tests/e2e/conftest.py::fresh_runtime` for real vault files and SQLite.
Use unit tests for pure normalization and arithmetic. Never point tests at
the user's data directories. See [ADR-012](../../../ADR/012-Ledger-Based-Vault.md).

## Goals / Non-Goals

Prove that each supported operation produces the intended business outcome
and that replay preserves it. Cover regular edits, history changes, archive
copies and interrupted operations. Do not redesign the UI, implement budgets,
replace SQLite, or test concurrent writers in this change.

## Decisions

1. **Two independent checks.** Assert expected accounts, rows and cents before
   replay. Then compare normalized snapshots. Replay alone cannot catch a bug
   shared by both paths. Read the live state before any startup hook can repair it.
2. **Compare meaning, not file bytes.** Key fixtures by stable account identity,
   never display names or regenerated row positions. Keep fingerprints, source
   multiplicity and group membership. Compare externally referenced IDs separately.
   Report differences by section and key. Use explicit dates and matching query
   scopes, including hidden accounts only where requested.
3. **One projection policy.** Route enablement changes through a vault operation
   shared by callers. Prefer rebuilding from enabled entries for rare history
   edits over subtracting rows, which fails with overlapping exports. Restore
   the import hash index from archived bytes. Resolve the active rules snapshot
   by ledger sequence, using the initial default only without a recorded update.
4. **Preserve identity before changing replay order.** Allocate durable account
   references independently of enabled-row order. For legacy histories resolve
   numeric references from original creation order, including disabled sources,
   before filtering. Validate against known account evidence. Never guess when
   references are ambiguous. Keep metadata for absent accounts dormant until
   their source returns. Preserve existing manual accounts.
5. **Publish complete states.** Validate candidate files and rules before
   activation. Distinguish rejection from a committed entry awaiting projection.
   Stage rebuilds in a sibling database, validate and close handles before
   replacement. Keep a failed projection visibly unavailable or stale until
   recovery. Retry committed work by ledger sequence, not by appending again.
6. **Keep generated histories incremental.** Replay a copy in a separate runtime,
   not the live path between every action. Penny has process-wide DB state;
   isolate the reference process or explicitly restore all bindings. Reset
   storage per example, including during shrinking.

## Risks / Trade-offs

- A rebuild costs time and temporary space. Exercise replacement failure with
  the previous database intact. Optimize only after equivalence is established.
- Historical references may be ambiguous. Fail with the affected sequence and
  remediation guidance, leaving the original archive untouched.
- Classification depends on Python rules. Use deterministic, self-contained
  rules in fixtures. Do not assume arbitrary external Python inputs reproduce.
- Keep failing reproductions on the implementation branch until fixes land.
  Do not merge disabled tests or permanent expected failures.

## Migration Plan

Start with fixture copies of existing histories. Verify old numeric references,
manual accounts and the default rules snapshot before introducing new writes.
Prefer a backward-compatible reader. If conversion is necessary, retain an
untouched backup, validate replay in a separate directory, and restore the old
vault and rebuild with the previous release on failure. Never rewrite bank files.

## Verification

Run each focused pytest module, then `uv run pytest tests/unit tests/e2e`
and `make lint`. Document the extended Hypothesis invocation in
`tests/TEST_STRATEGY.md`. Compare results, not line coverage.
