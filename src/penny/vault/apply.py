"""Apply log entries to the SQLite projection."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from penny.vault.account_refs import AccountRefs, build_account_refs
from penny.vault.config import VaultConfig
from penny.vault.ledger import LedgerEntry

if TYPE_CHECKING:
    import sqlite3

    from penny.ingest.base import BalanceSnapshot
    from penny.transactions import Transaction


@dataclass
class IngestResult:
    """Result of applying an ingest entry."""

    account_id: int
    account_bank: str
    account_label: str
    is_new_account: bool
    parser_name: str
    transactions_new: int
    transactions_duplicate: int
    transactions_total: int
    sections: dict[str, int]
    balance_snapshots_stored: int = 0
    sequence: int = 0  # ledger sequence of the applied entry


def compute_entry_hash(contents: Mapping[str, bytes]) -> str:
    """Duplicate-detection hash of an ingest entry.

    SHA-256 over the files' bytes joined in sorted filename order, so a batch is
    recognized as a retry regardless of upload order. Live ingest and replay both
    use this, which keeps the duplicate index identical before and after a rebuild.
    """
    return hashlib.sha256(b"".join(contents[name] for name in sorted(contents))).hexdigest()


def _account_present(conn, account_id: int) -> bool:
    return conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone() is not None


def _dormant(conn, account_id: int, refs: AccountRefs | None) -> bool:
    """True when the ledger knows the account but its source is not applied (disabled)."""
    return refs is not None and account_id in refs.known and not _account_present(conn, account_id)


def apply_ingest(
    entry: LedgerEntry,
    config: VaultConfig | None = None,
    refs: AccountRefs | None = None,
) -> IngestResult:
    """Apply an ingest entry to the SQLite projection.

    Reads the CSV files from the entry directory, parses them,
    reconciles the account, and stores transactions. The account takes its durable
    ledger reference as id, independent of which other entries are enabled.
    """
    from penny.accounts import (
        Subaccount,
        _create_account_direct,
        _find_account_by_bank_account_number_in_conn,
        _get_account_in_conn,
        _upsert_subaccounts_direct,
    )
    from penny.db import init_default_db, transaction
    from penny.ingest import CsvSource, match_source
    from penny.transactions import _store_transactions_direct

    if config is None:
        config = VaultConfig()

    if entry.entry_type != "ingest":
        raise ValueError(f"Expected ingest entry, got {entry.entry_type}")

    if refs is None:
        refs = build_account_refs(config)
    file_refs = refs.ingest_refs.get(entry.sequence)

    # Get manifest data from entry record
    manifest_data = entry.record

    # Initialize DB (idempotent, initializes schema too)
    init_default_db()

    all_transactions: list[Transaction] = []
    entry_bytes: dict[str, bytes] = {}
    revived_refs: list[int] = []  # accounts this entry brings back from absence
    all_balance_snapshots: list[tuple[str, BalanceSnapshot]] = []  # (csv_filename, snapshot)
    parser_name = manifest_data["parser"]
    account = None
    csv_files = manifest_data["csv_files"]

    with transaction() as conn:
        for index, csv_filename in enumerate(csv_files):
            source = CsvSource.from_path(
                entry.get_csv_path(config.path, csv_filename),
                filename=csv_filename,
            )

            parser = match_source(source, csv_type=manifest_data["parser"])
            parser_name = parser.name

            detection = parser.detect(source)
            if not detection.bank_account_number:
                raise ValueError("Cannot reconcile account without a bank account number")

            ref = file_refs[index] if file_refs else None
            if ref is not None:
                account = _get_account_in_conn(conn, ref, include_hidden=True)
            else:  # entry not recorded in the ledger: legacy lookup by identity
                account = _find_account_by_bank_account_number_in_conn(
                    conn,
                    detection.bank,
                    detection.bank_account_number,
                    include_hidden=False,
                )
            if account is None:
                if ref is not None and refs.first_seen.get(ref, entry.sequence) < entry.sequence:
                    revived_refs.append(ref)
                account = _create_account_direct(
                    conn,
                    account_id=ref,
                    bank=detection.bank,
                    bank_account_numbers=[detection.bank_account_number],
                    iban=detection.iban,  # Store IBAN for balance anchor matching
                    subaccounts={
                        subaccount_type: Subaccount(type=subaccount_type)
                        for subaccount_type in detection.detected_subaccounts
                    },
                    created_at=entry.timestamp,
                    updated_at=entry.timestamp,
                )
            else:
                _upsert_subaccounts_direct(conn, account.id, detection.detected_subaccounts)
                refreshed = _get_account_in_conn(conn, account.id, include_hidden=True)
                if refreshed is not None:
                    account = refreshed

            transactions = parser.parse(source, account_id=account.id)
            exported_on = parser.export_date(source)
            if exported_on is not None:
                covered = parser.covered_range(source)
                conn.execute(
                    "INSERT INTO account_exports (account_id, export_date, start_date, "
                    "end_date, declared, ledger_sequence) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        account.id,
                        exported_on.isoformat(),
                        covered[0].isoformat() if covered else None,
                        covered[1].isoformat() if covered else None,
                        int(covered[2]) if covered else 0,
                        entry.sequence,
                    ),
                )
            all_transactions.extend(transactions)

            entry_bytes[csv_filename] = source.raw_bytes

            # Extract balance snapshots from CSV
            balance_snapshots = parser.extract_balances(source)
            for snapshot in balance_snapshots:
                all_balance_snapshots.append((source.filename, snapshot))

        if account is None:
            raise ValueError("No CSV files in ingest entry")

        new_count, duplicate_count = _store_transactions_direct(
            conn,
            all_transactions,
            source_file=csv_files[0] if csv_files else "unknown",
            imported_at=entry.timestamp,
        )

        # The duplicate index is derived from the archived bytes of enabled imports
        conn.execute(
            "INSERT OR IGNORE INTO import_hashes (content_hash, ledger_sequence, created_at) "
            "VALUES (?, ?, ?)",
            (compute_entry_hash(entry_bytes), entry.sequence, entry.timestamp),
        )

    # An account that was absent comes back: earlier enabled entries about it, skipped
    # as dormant, take effect now, in ledger order.
    for revived in revived_refs:
        _apply_earlier_history(revived, entry.sequence, config, refs)

    # Build section counts
    section_counts = Counter(tx.subaccount_type for tx in all_transactions)

    # Store balance snapshots (outside the transaction block to avoid nested DB ops)
    balance_snapshots_stored = 0
    if all_balance_snapshots and account is not None:
        balance_snapshots_stored = _store_balance_snapshots(
            account_id=account.id,
            snapshots=all_balance_snapshots,
            ledger_sequence=entry.sequence,
        )

    return IngestResult(
        account_id=account.id,
        account_bank=account.bank,
        account_label=account.display_name or f"{account.bank} #{account.id}",
        is_new_account=account.created_at == account.updated_at,
        parser_name=parser_name,
        transactions_new=new_count,
        transactions_duplicate=duplicate_count,
        transactions_total=len(all_transactions),
        sections=dict(section_counts),
        balance_snapshots_stored=balance_snapshots_stored,
        sequence=entry.sequence,
    )


def _store_balance_snapshots(
    account_id: int,
    snapshots: list[tuple[str, BalanceSnapshot]],
    ledger_sequence: int,
) -> int:
    """Record CSV balances per subaccount and derive the account anchor per date.

    A bank export can be split across several files (Comdirect paginates long
    exports), and each page carries a closing balance only for the subaccounts that
    have rows on it. A balance missing from a file is unknown, not zero: balances are
    therefore kept per subaccount and merged across files and imports, and the
    account anchor for a date is rebuilt from all subaccounts known on that date.
    Returns the number of account anchors written (one per date).
    """
    from penny.accounts import _upsert_balance_anchor_direct
    from penny.balance_projection import NON_CASH_SUBACCOUNTS
    from penny.db import transaction

    if not snapshots:
        return 0

    dates: set[date] = set()
    with transaction() as conn:
        for _csv_filename, snapshot in snapshots:
            if snapshot.subaccount_type in NON_CASH_SUBACCOUNTS:
                continue
            conn.execute(
                """
                INSERT INTO subaccount_balances
                    (account_id, subaccount_type, balance_date, balance_cents, page,
                     ledger_sequence)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, subaccount_type, balance_date) DO UPDATE SET
                    balance_cents = excluded.balance_cents,
                    page = excluded.page,
                    ledger_sequence = excluded.ledger_sequence
                WHERE excluded.page <= subaccount_balances.page
                """,
                (
                    account_id,
                    snapshot.subaccount_type,
                    snapshot.snapshot_date.isoformat(),
                    snapshot.balance_cents,
                    snapshot.page,
                    ledger_sequence,
                ),
            )
            dates.add(snapshot.snapshot_date)

        for anchor_date in sorted(dates):
            total_cents = _account_balance_from_subaccounts(conn, account_id, anchor_date)
            _upsert_balance_anchor_direct(
                conn,
                account_id,
                anchor_date=anchor_date,
                balance_cents=total_cents,
                source="csv",
                ledger_sequence=ledger_sequence,
            )

    return len(dates)


def _account_balance_from_subaccounts(
    conn: sqlite3.Connection, account_id: int, on_date: date
) -> int:
    """Sum every cash subaccount's balance at the end of `on_date`.

    A subaccount without a balance on that date contributes its latest earlier
    balance plus its bookings since then. Subaccounts never seen with a balance
    before `on_date` contribute nothing.
    """
    row = conn.execute(
        """
        WITH latest AS (
            SELECT sb.subaccount_type, sb.balance_date, sb.balance_cents
            FROM subaccount_balances sb
            WHERE sb.account_id = :account_id AND sb.balance_date <= :on_date
              AND sb.balance_date = (
                  SELECT MAX(x.balance_date) FROM subaccount_balances x
                  WHERE x.account_id = sb.account_id
                    AND x.subaccount_type = sb.subaccount_type
                    AND x.balance_date <= :on_date
              )
        )
        SELECT COALESCE(SUM(
            l.balance_cents + COALESCE((
                SELECT SUM(t.amount_cents) FROM transactions t
                WHERE t.account_id = :account_id
                  AND t.subaccount_type = l.subaccount_type
                  AND t.date > l.balance_date AND t.date <= :on_date
            ), 0)
        ), 0) AS total
        FROM latest l
        """,
        {"account_id": account_id, "on_date": on_date.isoformat()},
    ).fetchone()
    return int(row[0])


def _apply_earlier_history(
    account_id: int, before_sequence: int, config: VaultConfig, refs: AccountRefs
) -> None:
    """Apply enabled entries before `before_sequence` that concern one revived account."""
    from penny.vault.ledger import Ledger

    for earlier in sorted(Ledger(config.path).read_entries(), key=lambda e: e.sequence):
        if earlier.sequence >= before_sequence or not earlier.enabled:
            continue
        if earlier.entry_type == "balance":
            _apply_balance(earlier, config, refs, only_account=account_id)
        elif earlier.entry_type == "mutation":
            record = earlier.record
            kind = record["mutation_type"]
            if kind in {
                "account_updated",
                "account_hidden",
                "subaccounts_upserted",
                "warning_acknowledged",
            }:
                if str(record.get("entity_id", "")) == str(account_id):
                    _apply_mutation_entry(earlier, config, refs)
            elif kind == "transactions_stored":
                _apply_mutation_entry(earlier, config, refs, only_account=account_id)


def apply_entry(entry: LedgerEntry, config: VaultConfig, refs: AccountRefs | None = None) -> None:
    """Apply a ledger entry to the projection.

    Dispatches to the appropriate handler based on entry type. `refs` carries the
    durable account references; it is derived from the ledger when not supplied.
    """
    if refs is None and entry.entry_type in {"ingest", "mutation", "balance"}:
        refs = build_account_refs(config)
    match entry.entry_type:
        case "ingest":
            apply_ingest(entry, config, refs)
        case "balance":
            _apply_balance(entry, config, refs)
        case "rules":
            _apply_rules(entry, config)
        case "mutation":
            _apply_mutation_entry(entry, config, refs)
        case _:
            raise ValueError(f"Unknown entry type: {entry.entry_type}")


def _apply_balance(
    entry: LedgerEntry,
    config: VaultConfig,
    refs: AccountRefs | None = None,
    only_account: int | None = None,
) -> None:
    """Apply balance entry to balance_anchors table (dormant while the account is absent)."""
    from penny.accounts import upsert_balance_anchor
    from penny.db import transaction

    _ = config  # unused but required by interface
    record = entry.record
    # Balance entries have a list of snapshots
    for snapshot in record.get("snapshots", []):
        if only_account is not None and snapshot["account_id"] != only_account:
            continue
        with transaction() as conn:
            if _dormant(conn, snapshot["account_id"], refs):
                continue
        snapshot_date = date.fromisoformat(snapshot["snapshot_date"])
        upsert_balance_anchor(
            snapshot["account_id"],
            anchor_date=snapshot_date,
            balance_cents=snapshot["balance_cents"],
            note=snapshot.get("note"),
            source="tsv_import",
            ledger_sequence=entry.sequence,
        )


def _apply_rules(entry: LedgerEntry, config: VaultConfig) -> None:
    """Apply rules entry - rules file already exists on disk, nothing to apply."""
    pass


def _apply_mutation_entry(
    entry: LedgerEntry,
    config: VaultConfig,
    refs: AccountRefs | None = None,
    only_account: int | None = None,
) -> None:
    """Apply a mutation entry from the ledger."""
    record = entry.record
    mutation_type = record["mutation_type"]
    entity_id = record.get("entity_id", "")
    payload = record.get("payload", {})

    _apply_mutation_data(
        mutation_type=mutation_type,
        entity_id=entity_id,
        payload=payload,
        timestamp=entry.timestamp,
        refs=refs,
        sequence=entry.sequence,
        only_account=only_account,
    )


def _apply_mutation_data(
    *,
    mutation_type: str,
    entity_id: str,
    payload: dict,
    timestamp: str,
    refs: AccountRefs | None = None,
    sequence: int | None = None,
    only_account: int | None = None,
) -> None:
    """Apply mutation data to the SQLite projection.

    Mutations on accounts whose source is currently disabled stay dormant: they are
    skipped here and take effect again when a rebuild includes that source.
    """
    from penny.accounts import (
        Subaccount,
        _create_account_direct,
        _soft_delete_account_direct,
        _update_account_metadata_direct,
        _upsert_subaccounts_direct,
    )
    from penny.db import transaction

    with transaction() as conn:
        if mutation_type in {
            "account_updated",
            "account_hidden",
            "subaccounts_upserted",
            "warning_acknowledged",
        } and (_dormant(conn, int(entity_id), refs)):
            return

        if mutation_type == "account_created":
            _create_account_direct(
                conn,
                account_id=refs.created_refs.get(sequence) if refs and sequence else None,
                bank=payload["bank"],
                bank_account_numbers=payload.get("bank_account_numbers") or [],
                display_name=payload.get("display_name"),
                iban=payload.get("iban"),
                holder=payload.get("holder"),
                notes=payload.get("notes"),
                subaccounts={
                    item["type"]: Subaccount(
                        type=item["type"], display_name=item.get("display_name")
                    )
                    for item in payload.get("subaccounts", [])
                },
                created_at=timestamp,
                updated_at=timestamp,
            )
            return

        if mutation_type == "account_updated":
            _update_account_metadata_direct(
                conn,
                int(entity_id),
                updated_at=timestamp,
                **payload,
            )
            return

        if mutation_type == "account_hidden":
            _soft_delete_account_direct(conn, int(entity_id), updated_at=timestamp)
            return

        if mutation_type == "warning_acknowledged":
            conn.execute(
                "INSERT OR IGNORE INTO acknowledged_warnings (account_id, warning_id) VALUES (?, ?)",
                (int(entity_id), payload["warning_id"]),
            )
            return

        if mutation_type == "subaccounts_upserted":
            _upsert_subaccounts_direct(conn, int(entity_id), payload.get("subaccount_types", []))
            return

        if mutation_type == "transactions_stored":
            from penny.transactions import Transaction, _store_transactions_direct

            transactions = [
                Transaction(
                    fingerprint=item["fingerprint"],
                    account_id=item["account_id"],
                    subaccount_type=item["subaccount_type"],
                    date=date.fromisoformat(item["date"]),
                    payee=item["payee"],
                    memo=item["memo"],
                    amount_cents=item["amount_cents"],
                    value_date=date.fromisoformat(item["value_date"])
                    if item.get("value_date")
                    else None,
                    transaction_type=item.get("transaction_type") or "",
                    reference=item.get("reference"),
                    raw_buchungstext=item.get("raw_buchungstext") or "",
                    raw_row=item.get("raw_row") or {},
                    category=item.get("category"),
                    classification_rule=item.get("classification_rule"),
                    group_id=item.get("group_id"),
                )
                for item in payload.get("transactions", [])
                if not _dormant(conn, item["account_id"], refs)
                and (only_account is None or item["account_id"] == only_account)
            ]
            _store_transactions_direct(
                conn,
                transactions,
                source_file=payload.get("source_file"),
                imported_at=timestamp,
            )
            return

        if mutation_type == "groups_applied":
            # Legacy: groups are now computed from rules, not stored in ledger
            # Skip this mutation type during replay for backwards compatibility
            return

        if mutation_type == "rules_updated":
            return

        raise ValueError(f"Unknown mutation type: {mutation_type}")
