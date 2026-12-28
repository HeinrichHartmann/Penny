"""Read-only logical snapshots of the Penny projection, for replay comparisons.

Snapshots are plain dicts keyed by stable logical identity (bank + account
numbers, transaction fingerprint), never by generated row IDs or display names.
Incidental values (timestamps, result order) are excluded.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date

from penny.accounts import get_account_balance_at_date
from penny.db import connect
from penny.transactions import TransactionFilter, list_transactions

Snapshot = dict[str, dict]


def account_key(bank: str, numbers: list[str], display_name: str | None) -> str:
    """Stable identity: bank plus sorted account numbers; manual accounts fall back to name."""
    if numbers:
        return f"{bank}:{'+'.join(sorted(numbers))}"
    return f"{bank}:manual:{display_name or ''}"


def capture_state(
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    balance_date: date,
    include_hidden: bool = True,
) -> Snapshot:
    """Capture logical financial state without modifying anything.

    Args:
        from_date/to_date: Explicit scope for report totals.
        balance_date: Explicit date for projected balances.
        include_hidden: Include hidden accounts in transactions and totals.
    """
    with closing(connect()) as conn:
        conn.row_factory = sqlite3.Row
        acct_rows = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
        idents = conn.execute(
            "SELECT account_id, identifier_value FROM account_identifiers"
        ).fetchall()
        subs = conn.execute("SELECT account_id, type, display_name FROM subaccounts").fetchall()
        anchors = conn.execute(
            "SELECT account_id, anchor_date, balance_cents, note FROM balance_anchors"
        ).fetchall()
        hashes = conn.execute("SELECT content_hash, ledger_sequence FROM import_hashes").fetchall()

    numbers_by_id: dict[int, list[str]] = {}
    for row in idents:
        numbers_by_id.setdefault(row["account_id"], []).append(row["identifier_value"])

    key_by_id: dict[int, str] = {}
    accounts: dict[str, dict] = {}
    for row in acct_rows:
        key = account_key(row["bank"], numbers_by_id.get(row["id"], []), row["display_name"])
        key_by_id[row["id"]] = key
        accounts[key] = {
            "display_name": row["display_name"],
            "iban": row["iban"],
            "holder": row["holder"],
            "notes": row["notes"],
            "hidden": bool(row["hidden"]),
            "subaccounts": {
                s["type"]: s["display_name"] for s in subs if s["account_id"] == row["id"]
            },
        }

    transactions: dict[str, dict] = {}
    all_txs = list_transactions(limit=None, neutralize=False, include_hidden=True)
    for tx in all_txs:
        transactions[tx.fingerprint] = {
            "account": key_by_id.get(tx.account_id, f"?{tx.account_id}"),
            "date": tx.date.isoformat(),
            "amount_cents": tx.amount_cents,
            "payee": tx.payee,
            "category": tx.category,
            "rule": tx.classification_rule,
        }

    groups: dict[str, list[str]] = {}
    for tx in all_txs:
        if tx.group_id and tx.group_id != tx.fingerprint:
            groups.setdefault(tx.group_id, []).append(tx.fingerprint)
    # group ids are derived labels; compare membership only
    transfer_groups = {
        "|".join(sorted(members)): {"size": len(members)}
        for members in groups.values()
        if len(members) > 1
    }

    anchor_state: dict[str, dict] = {}
    for row in anchors:
        key = f"{key_by_id.get(row['account_id'], '?')}@{row['anchor_date']}"
        anchor_state[key] = {"balance_cents": row["balance_cents"], "note": row["note"]}

    balances: dict[str, dict] = {}
    for acct_id, key in key_by_id.items():
        result = get_account_balance_at_date(acct_id, balance_date)
        balances[key] = {"balance_cents": result[0] if result else None}

    flt = TransactionFilter(from_date=from_date, to_date=to_date)
    totals: dict[str, dict] = {}
    for label, neutralize in (("raw", False), ("neutralized", True)):
        txs = list_transactions(
            filters=flt, limit=None, neutralize=neutralize, include_hidden=include_hidden
        )
        totals[label] = {
            "count": len(txs),
            "income_cents": sum(t.amount_cents for t in txs if t.amount_cents > 0),
            "expense_cents": sum(t.amount_cents for t in txs if t.amount_cents < 0),
            "net_cents": sum(t.amount_cents for t in txs),
        }

    return {
        "accounts": accounts,
        "transactions": transactions,
        "transfer_groups": transfer_groups,
        "anchors": anchor_state,
        "balances": balances,
        "totals": totals,
        "import_hashes": {h["content_hash"]: {"sequence": h["ledger_sequence"]} for h in hashes},
    }


def diff_states(
    expected: Snapshot, actual: Snapshot, *, ignore_sections: frozenset[str] = frozenset()
) -> list[str]:
    """Return human-readable differences as `section[key].field: expected != actual`."""
    problems: list[str] = []
    for section in sorted((set(expected) | set(actual)) - ignore_sections):
        left, right = expected.get(section, {}), actual.get(section, {})
        for key in sorted(set(left) | set(right)):
            if key not in right:
                problems.append(f"{section}[{key}]: missing in actual (expected {left[key]})")
            elif key not in left:
                problems.append(f"{section}[{key}]: unexpected in actual ({right[key]})")
            else:
                for field in sorted(set(left[key]) | set(right[key])):
                    a, b = left[key].get(field), right[key].get(field)
                    if a != b:
                        problems.append(f"{section}[{key}].{field}: {a!r} != {b!r}")
    return problems


def assert_states_equal(
    expected: Snapshot, actual: Snapshot, *, ignore_sections: frozenset[str] = frozenset()
) -> None:
    problems = diff_states(expected, actual, ignore_sections=ignore_sections)
    assert not problems, "Logical state differs:\n  " + "\n  ".join(problems)
