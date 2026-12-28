"""Replay engine - rebuild state from vault ledger."""

from __future__ import annotations

from dataclasses import dataclass

from penny.db import staged_projection, transaction
from penny.runtime_rules import run_stored_rules
from penny.vault.account_refs import AccountRefs, build_account_refs
from penny.vault.apply import apply_entry
from penny.vault.config import VaultConfig
from penny.vault.ledger import Ledger


@dataclass
class ReplayResult:
    """Result of a vault replay operation."""

    entries_processed: int
    entries_by_type: dict[str, int]

    def __repr__(self) -> str:
        return f"ReplayResult(entries={self.entries_processed}, types={self.entries_by_type})"


class ReplayEngine:
    """Rebuild the SQLite projection from vault ledger."""

    def __init__(self, config: VaultConfig | None = None):
        if config is None:
            config = VaultConfig()
        self.config = config
        self.ledger = Ledger(config.path)

    def replay(self) -> ReplayResult:
        """Replay all ledger entries and rebuild database.

        Publish the rebuilt database only after classification succeeds.
        All entry types (ingest, rules, balance, mutation) are processed
        in sequence order from history.tsv.

        Returns:
            ReplayResult with counts of entries processed.
        """
        refs = build_account_refs(self.config, validate=True)
        with staged_projection():
            return self._rebuild(refs)

    def _rebuild(self, refs: AccountRefs) -> ReplayResult:
        entries_processed = 0
        entries_by_type: dict[str, int] = {}

        # Replay all enabled entries from history.tsv (includes mutations now)
        last_seq = 0
        for entry in self.ledger.read_entries():
            if entry.enabled:
                apply_entry(entry, self.config, refs)
                entries_processed += 1
                entries_by_type[entry.entry_type] = entries_by_type.get(entry.entry_type, 0) + 1
                last_seq = entry.sequence

        # Dormant accounts keep their references reserved for later creations.
        _reserve_account_refs(refs.max_ref)

        # Set the last applied sequence so incremental updates work correctly
        if last_seq > 0:
            _set_last_applied_seq(last_seq)

        _restore_runtime_classifications(self.config)

        return ReplayResult(
            entries_processed=entries_processed,
            entries_by_type=entries_by_type,
        )


def _reserve_account_refs(max_ref: int) -> None:
    """Keep SQLite from reusing account ids that the ledger has allocated."""
    if max_ref <= 0:
        return
    with transaction() as conn:
        updated = conn.execute(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'accounts'", (max_ref,)
        ).rowcount
        if updated == 0:
            conn.execute(
                "INSERT INTO sqlite_sequence (name, seq) VALUES ('accounts', ?)", (max_ref,)
            )


def _ensure_projection_state() -> None:
    with transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projection_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )


def _get_last_applied_seq() -> int:
    """Get the last applied ledger sequence number."""
    _ensure_projection_state()
    with transaction() as conn:
        row = conn.execute(
            "SELECT value FROM projection_state WHERE key = 'last_applied_seq'"
        ).fetchone()
        return int(row["value"]) if row is not None else 0


def _set_last_applied_seq(seq: int) -> None:
    """Set the last applied ledger sequence number."""
    _ensure_projection_state()
    with transaction() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO projection_state (key, value)
            VALUES ('last_applied_seq', ?)
            """,
            (str(seq),),
        )


def apply_pending_mutations(
    config: VaultConfig | None = None, *, upto_seq: int | None = None
) -> ReplayResult:
    """Apply new ledger entries since last applied.

    Args:
        config: Vault configuration.
        upto_seq: If provided, only apply entries up to this sequence number.
    """
    if config is None:
        config = VaultConfig()

    ledger = Ledger(config.path)
    last_applied = _get_last_applied_seq()
    refs = build_account_refs(config)

    entries_processed = 0
    entries_by_type: dict[str, int] = {}

    for entry in ledger.read_entries():
        if entry.sequence <= last_applied:
            continue
        if upto_seq is not None and entry.sequence > upto_seq:
            break
        if not entry.enabled:
            continue
        apply_entry(entry, config, refs)
        entries_processed += 1
        entries_by_type[entry.entry_type] = entries_by_type.get(entry.entry_type, 0) + 1
        _set_last_applied_seq(entry.sequence)

    return ReplayResult(
        entries_processed=entries_processed,
        entries_by_type=entries_by_type,
    )


def _restore_runtime_classifications(config: VaultConfig) -> None:
    """Restore runtime classifications from latest rules snapshot."""
    run_stored_rules(config=config)


def replay_vault(config: VaultConfig | None = None) -> ReplayResult:
    """Convenience function to replay the vault."""
    engine = ReplayEngine(config)
    return engine.replay()
