"""The one place account balances are computed.

Two kinds of known balances feed this module:

- subaccount balances, read from bank exports (table `subaccount_balances`);
- account balance anchors (table `balance_anchors`): the sum of the subaccount
  balances on an export day, or a balance the user entered.

Everything else is a projection from those through the booked transactions:

    balance(day) = known balance + cash bookings between its date and `day`

with anchors resolving each other backward (see `balance_projection`). Cards,
the balance chart, the transactions list and the import flow all read balances
through the functions here, so they cannot disagree.

Depot rows are not cash (`NON_CASH_SUBACCOUNTS`) and never move a balance.
Anchors are never transactions: transaction lists and their totals stay plain sums.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from datetime import date, timedelta

from penny.balance_projection import NON_CASH_SUBACCOUNTS, build_balance_series
from penny.db import connect

_NON_CASH_SQL = ",".join(f"'{s}'" for s in sorted(NON_CASH_SUBACCOUNTS))


# ── Subaccount level ─────────────────────────────────────────────────────────


def subaccount_balances_at(conn: sqlite3.Connection, account_id: int, on_date: date) -> list[dict]:
    """Each subaccount's balance at the end of `on_date`.

    A subaccount contributes its latest known balance on or before `on_date`
    plus its own bookings since. Subaccounts never seen with a balance by then
    (a depot) are left out.
    """
    rows = conn.execute(
        """
        SELECT sb.subaccount_type, sb.balance_date,
               sb.balance_cents + COALESCE((
                   SELECT SUM(t.amount_cents) FROM transactions t
                   WHERE t.account_id = sb.account_id
                     AND t.subaccount_type = sb.subaccount_type
                     AND t.date > sb.balance_date AND t.date <= :on_date
               ), 0) AS balance_cents
        FROM subaccount_balances sb
        WHERE sb.account_id = :account_id AND sb.balance_date = (
            SELECT MAX(x.balance_date) FROM subaccount_balances x
            WHERE x.account_id = sb.account_id
              AND x.subaccount_type = sb.subaccount_type
              AND x.balance_date <= :on_date
        )
        ORDER BY sb.subaccount_type
        """,
        {"account_id": account_id, "on_date": on_date.isoformat()},
    ).fetchall()
    return [
        {
            "type": row[0],
            "balance_date": row[1],
            "balance_cents": int(row[2]),
        }
        for row in rows
    ]


def account_balance_from_subaccounts(
    conn: sqlite3.Connection, account_id: int, on_date: date
) -> int:
    """An account's balance at the end of `on_date`: the sum of its subaccounts."""
    return sum(s["balance_cents"] for s in subaccount_balances_at(conn, account_id, on_date))


# ── Account level ────────────────────────────────────────────────────────────


def load_anchors(account_ids: Iterable[int]) -> dict[int, list[dict]]:
    """Balance anchors per account, oldest first."""
    ids = sorted(set(account_ids))
    result: dict[int, list[dict]] = {i: [] for i in ids}
    if not ids:
        return result
    with closing(connect()) as conn:
        rows = conn.execute(
            f"""
            SELECT account_id, anchor_date, balance_cents FROM balance_anchors
            WHERE account_id IN ({",".join("?" * len(ids))})
            ORDER BY account_id, anchor_date
            """,
            ids,
        ).fetchall()
    for row in rows:
        result[row[0]].append({"account_id": row[0], "date": row[1], "balance_cents": row[2]})
    return result


def load_daily_cash_saldo(account_ids: Iterable[int]) -> dict[int, dict[str, int]]:
    """Net cash booked per account and day, over the full history."""
    ids = sorted(set(account_ids))
    result: dict[int, dict[str, int]] = {i: {} for i in ids}
    if not ids:
        return result
    with closing(connect()) as conn:
        rows = conn.execute(
            f"""
            SELECT account_id, date, SUM(amount_cents) FROM transactions
            WHERE account_id IN ({",".join("?" * len(ids))})
              AND COALESCE(subaccount_type, '') NOT IN ({_NON_CASH_SQL})
            GROUP BY account_id, date
            """,
            ids,
        ).fetchall()
    for account_id, day, saldo in rows:
        result[account_id][day] = int(saldo)
    return result


def balance_series(
    anchors: list[dict],
    saldo_by_date: dict[str, int],
    extra_dates: Iterable[str] = (),
) -> tuple[dict[str, int], list[dict]]:
    """Daily end-of-day balances of one account, plus anchor inconsistencies.

    Covers every day from the earliest booking, anchor or extra date through
    the latest one. Returns ({}, []) for an account without anchors.
    """
    if not anchors:
        return {}, []
    relevant = [*saldo_by_date, *(a["date"] for a in anchors), *extra_dates]
    first = date.fromisoformat(min(relevant))
    last = date.fromisoformat(max(relevant))
    # The range is shifted by one day; kept as is so existing series are unchanged.
    days = [(first + timedelta(days=i + 1)).isoformat() for i in range((last - first).days + 1)]
    balances, deltas, _anchors = build_balance_series(days, saldo_by_date, anchors)
    return balances, deltas


def balance_at(account_id: int, on_date: date) -> tuple[int, str] | None:
    """An account's balance at the end of `on_date`, with the day it refers to.

    None when the account has no known balance at all.
    """
    return balances_at([account_id], on_date).get(account_id)


def balances_at(account_ids: Iterable[int], on_date: date) -> dict[int, tuple[int, str]]:
    """`balance_at` for several accounts; accounts without anchors are left out."""
    ids = list(account_ids)
    anchors = load_anchors(ids)
    saldo = load_daily_cash_saldo(ids)
    target = on_date.isoformat()
    result: dict[int, tuple[int, str]] = {}
    for account_id in ids:
        balances, _ = balance_series(anchors[account_id], saldo[account_id], [target])
        for day in sorted(balances, reverse=True):
            if day <= target:
                result[account_id] = (balances[day], day)
                break
    return result


__all__ = [
    "NON_CASH_SUBACCOUNTS",
    "account_balance_from_subaccounts",
    "balance_at",
    "balance_series",
    "balances_at",
    "load_anchors",
    "load_daily_cash_saldo",
    "subaccount_balances_at",
]
