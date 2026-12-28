## 1. Replay equivalence (penny-2ib)

- [x] 1.1 Build a read-only snapshot helper under `tests/` for `fresh_runtime`, with explicit scopes and stable comparison keys.
- [x] 1.2 Compare a populated projection with two rebuilds and check that a deliberate discrepancy identifies the affected key and values.

## 2. Deterministic regressions (penny-7o0, requires penny-2ib)

- [x] 2.1 Add duplicate, overlapping import, disable and re-enable histories. Assert live results before replay.
- [x] 2.2 Exercise rename, hide, balance and manual account mutations around changes to early imports.
- [x] 2.3 Exercise copied rules with reversed timestamps and duplicate retries after restart. Record which assertions fail on the baseline.

Baseline (tests/e2e/test_vault_regressions.py; 1 control passes, 5 regressions fail by design, unfixed):

- `test_overlapping_statements_disable_and_reenable`: live projection keeps X after disabling A (toggle only deletes anchors).
- `test_duplicate_retry_survives_rebuild`: after rebuild a duplicate upload returns 200 (import_hashes not restored by replay).
- `test_removing_earlier_account_source_keeps_later_account_identity`: rebuild with A disabled raises FOREIGN KEY error (numeric account ids in ledger).
- `test_hide_later_account_then_restore_source_hides_only_that_account`: hide lands on the wrong account after A returns.
- `test_copied_archive_uses_latest_ledger_rules_not_file_mtime`: older rules win by file mtime.

## 3. Deterministic projection (penny-l3x, requires penny-7o0)

- [x] 3.1 Resolve durable account references and test legacy, dormant and ambiguous references before changing replay behavior.
- [x] 3.2 Unify toggle and rebuild behavior, including duplicate detection and derived classifications.
- [x] 3.3 Select active rules by ledger order and verify default-only vaults, copied histories and missing snapshots.
- [x] 3.4 Run all phase 2 cases without skips or expected failures, including API, startup and CLI rebuild paths.

Phase 3 result: all 5 baseline regressions pass without edits to their assertions (one test miscounted an `init` ledger entry; corrected 2 -> 1). Added tests/e2e/test_deterministic_projection.py (11 tests: legacy/dormant/ambiguous references, CLI and startup rebuild dedup, ledger-ordered rules).
Implementation: `vault/account_refs.py` (durable references), `vault/history.py` (single enablement operation, rebuild-based), `latest_rules_path` by ledger sequence, import hashes restored in `apply_ingest`.

Phase 3 follow-up (P0 review): tests/e2e/test_hash_and_revival_regressions.py added first and confirmed failing (4), then fixed.
- Batch ingests: one shared `compute_entry_hash` (sorted-filename combined bytes) for live ingest and replay; replay stores one hash per entry, so retry detection and the index are identical before and after rebuild.
- Mutations survive disabling one source while another remains: refs record `first_seen`; when an ingest revives an absent account, earlier enabled entries about it (renames, hides, snapshots, transactions) are applied in ledger order, live and in replay.
- vault/__init__.py line endings restored to CRLF (diff is 2 lines).

- [x] 3.5 Preserve both the ledger flag and previous SQLite projection on failed toggles. Cover missing active rules files, missing rules directories, publication failure and successful retry in `tests/e2e/test_deterministic_projection.py`.

## 4. Financial reconciliation (penny-qzg, independent)

- [x] 4.1 Check in synthetic statements, rules, snapshots, hand calculations and expected integer cents under `tests/fixtures/golden/`.
- [x] 4.2 Check raw and neutralized account scopes, filtered totals, period boundaries, pivot partitions and balance discrepancies.

Phase 4 result: golden dataset under tests/fixtures/golden/ (README with derivations, expected.json typed by hand), 55 checks in tests/e2e/test_financial_reconciliation.py. One real defect found and fixed: import and replay classified but never re-linked transfers, so a rebuilt vault reported different neutralized totals (`run_stored_rules` now runs the full pipeline). Cross-endpoint single-account neutralization agrees (summary, list, pivots).

## 5. Failure recovery (penny-qi6, requires penny-2ib)

- [x] 5.1 Inject pre-commit validation and write failures, invalid rules and errors after ledger publication. Check caller-visible outcomes.
- [x] 5.2 Exercise interrupted projection replacement and restart using real temporary files. Verify safe retries and last-good state.
- [x] 5.3 Correct any broken recovery paths and demonstrate exact-once outcomes after repeated retries.

Phase 5 result: tests/e2e/test_vault_recovery.py (9 tests, real files, faults via permissions, corrupted archives and a failing replacement). Baseline had 7 failures; two scenarios (mid-replay failure, replacement failure) were already survivable thanks to staged_projection in eb23e86 and stay as regression controls. Fixes: candidate rules are loaded in isolation before publication (`InvalidRulesError`, HTTP 400); statements are parsed before publication (`InvalidStatementError`); archive files are removed when publication fails; the duplicate hash is stored only by apply, never before it; a committed-but-unapplied entry is finished on retry by `content_hash` instead of appending again (`CommittedImportError`, HTTP 500 with X-Penny-Committed-Sequence and X-Penny-Failed-Step headers, and the entry number in the message); `IngestResult.sequence`.
Test harness: tests/conftest.py sandboxes PENNY_VAULT_DIR/PENNY_DATA_DIR for the whole session after a `monkeypatch.undo()` in one of my tests briefly pointed two runs at the default vault (database mtime unchanged, no writes).

## 6. Stateful testing (penny-goy, requires penny-l3x and penny-qzg)

- [x] 6.1 Add Hypothesis to the dev group and update the lockfile. Build a small independent state model using the synthetic fixtures.
- [x] 6.2 Generate legal operation histories and compare live outcomes to the model and isolated replay.
- [x] 6.3 Document bounded, extended and reproduction commands. Demonstrate shrinking with a temporary defect, then remove it.
- [x] 6.4 Run the complete backend suite and lint. Preserve discovered minimal regressions as deterministic cases.

Phase 6: `tests/e2e/test_stateful_histories.py` checks golden statement histories
against a fresh archive replay after every operation. With seed 42, a temporary
one-cent offset shrank to importing January A and recording a zero balance.
Fixed regressions cover empty snapshot notes, archived account identity and
removing a transfer predicate. See `tests/TEST_STRATEGY.md` for run profiles.
