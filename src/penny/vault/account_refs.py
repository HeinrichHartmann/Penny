"""Durable account references for the vault ledger.

Ledger mutations, balance snapshots and stored transactions refer to accounts by
numeric id. Those ids were allocated in the order accounts were first created,
which includes sources that may be disabled later. Replaying only enabled entries
must therefore not renumber accounts.

This module simulates account creation over the *whole* ledger (enabled or not) to
recover each account's original reference. Replay then materializes accounts with
exactly those ids, and keeps mutations for absent accounts dormant until their
source returns.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from penny.vault.config import VaultConfig
from penny.vault.ledger import Ledger


class AccountReferenceError(ValueError):
    """A ledger entry refers to an account that cannot be identified unambiguously."""

    def __init__(self, sequence: int, detail: str):
        self.sequence = sequence
        self.detail = detail
        super().__init__(
            f"Ledger entry {sequence}: {detail}. "
            "The vault was left untouched; correct or disable that entry and rebuild."
        )


@dataclass
class AccountRefs:
    """Original account references recovered from the ledger."""

    # ledger sequence of an ingest entry -> account reference per CSV file, in order
    ingest_refs: dict[int, list[int]] = field(default_factory=dict)
    # ledger sequence of an `account_created` mutation -> account reference
    created_refs: dict[int, int] = field(default_factory=dict)
    # every reference allocated by the ledger
    known: set[int] = field(default_factory=set)
    # ledger sequence of the first entry that allocated each reference
    first_seen: dict[int, int] = field(default_factory=dict)
    # (bank, account number) evidence per reference
    identities: dict[int, set[tuple[str, str]]] = field(default_factory=dict)

    @property
    def max_ref(self) -> int:
        return max(self.known, default=0)


def _detect_identity(config: VaultConfig, entry) -> list[tuple[str, str]]:
    """Return (bank, account number) for each CSV file of an ingest entry."""
    from penny.ingest import CsvSource, match_source

    identities: list[tuple[str, str]] = []
    for csv_filename in entry.record["csv_files"]:
        path = entry.get_csv_path(config.path, csv_filename)
        try:
            source = CsvSource.from_path(path, filename=csv_filename)
            parser = match_source(source, csv_type=entry.record["parser"])
            detection = parser.detect(source)
        except Exception as exc:  # unreadable archive: cannot establish identity
            raise AccountReferenceError(
                entry.sequence, f"cannot identify account of {csv_filename}: {exc}"
            ) from exc
        if not detection.bank_account_number:
            raise AccountReferenceError(
                entry.sequence, f"no account number detected in {csv_filename}"
            )
        identities.append((detection.bank, detection.bank_account_number))
    return identities


def build_account_refs(config: VaultConfig, *, validate: bool = False) -> AccountRefs:
    """Simulate account creation over the full ledger.

    Args:
        config: Vault to read.
        validate: Also verify that every enabled entry refers to a known account and
            that recorded bank/number evidence agrees with the recovered identity.
            Raises `AccountReferenceError` naming the first offending sequence.
    """
    entries = Ledger(config.path).read_entries()
    refs = AccountRefs()
    by_identity: dict[tuple[str, str], int] = {}
    hidden: set[int] = set()
    next_ref = 0

    def allocate(identities: list[tuple[str, str]], sequence: int) -> int:
        nonlocal next_ref
        next_ref += 1
        refs.known.add(next_ref)
        refs.first_seen[next_ref] = sequence
        refs.identities[next_ref] = set(identities)
        for identity in identities:
            by_identity[identity] = next_ref
        return next_ref

    for entry in sorted(entries, key=lambda e: e.sequence):
        if entry.entry_type == "ingest":
            resolved: list[int] = []
            for identity in _detect_identity(config, entry):
                ref = by_identity.get(identity)
                # Legacy imports allocated a new ID after a hide. Preserve those
                # IDs so subsequent mutations still address the original accounts.
                if ref in hidden and not entry.record.get("include_hidden_accounts"):
                    ref = None
                if ref is None:
                    ref = allocate([identity], entry.sequence)
                resolved.append(ref)
            refs.ingest_refs[entry.sequence] = resolved
        elif entry.entry_type == "mutation":
            record = entry.record
            kind = record["mutation_type"]
            if kind == "account_created":
                payload = record.get("payload", {})
                bank = payload["bank"]
                numbers = payload.get("bank_account_numbers") or []
                refs.created_refs[entry.sequence] = allocate(
                    [(bank, n) for n in numbers], entry.sequence
                )
            elif kind == "account_hidden":
                ref = _entity_ref(record)
                if ref is not None:
                    hidden.add(ref)

    if validate:
        _validate(entries, refs)
    return refs


def _entity_ref(record: dict) -> int | None:
    value = record.get("entity_id", "")
    return int(value) if str(value).isdigit() else None


def _validate(entries, refs: AccountRefs) -> None:
    for entry in entries:
        if not entry.enabled:
            continue
        if entry.entry_type == "mutation":
            record = entry.record
            kind = record["mutation_type"]
            if kind in {
                "account_updated",
                "account_hidden",
                "subaccounts_upserted",
                "warning_acknowledged",
            }:
                ref = _entity_ref(record)
                if ref not in refs.known:
                    raise AccountReferenceError(
                        entry.sequence,
                        f"{kind} refers to account {record.get('entity_id')!r}, "
                        "which no ledger entry creates",
                    )
            elif kind == "transactions_stored":
                for item in record.get("payload", {}).get("transactions", []):
                    if item["account_id"] not in refs.known:
                        raise AccountReferenceError(
                            entry.sequence,
                            f"transactions refer to account {item['account_id']}, "
                            "which no ledger entry creates",
                        )
        elif entry.entry_type == "balance":
            for snapshot in entry.record.get("snapshots", []):
                ref = snapshot.get("account_id")
                if ref not in refs.known:
                    raise AccountReferenceError(
                        entry.sequence,
                        f"balance snapshot refers to account {ref}, which no ledger entry creates",
                    )
                key = snapshot.get("account_key")
                identities = refs.identities.get(ref, set())
                if key and identities and "/" in key:
                    bank, number = key.split("/", 1)
                    if (bank, number) not in identities:
                        raise AccountReferenceError(
                            entry.sequence,
                            f"balance for {key} refers to account {ref}, "
                            f"which belongs to {sorted(identities)}",
                        )
