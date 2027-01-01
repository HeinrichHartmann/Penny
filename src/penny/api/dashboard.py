"""Dashboard API router - analytics and visualization endpoints."""

from collections import defaultdict
from datetime import date

import pandas as pd
from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from penny.api.helpers import (
    category_bucket,
    period_key,
    period_label,
    roll_up_top_buckets,
    sort_period_keys,
)
from penny.balance_projection import NON_CASH_SUBACCOUNTS, build_balance_series
from penny.db import connect
from penny.reports import generate_pivot_text, generate_report_text
from penny.sql import (
    breakout_query,
    cashflow_query,
    categories_query,
    pivot_query,
    summary_query,
    tree_query,
)
from penny.transactions import TransactionFilter, list_transactions

router = APIRouter(prefix="/api", tags=["dashboard"])


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def _parse_account_ids(value: str | None) -> frozenset[int] | None:
    if value is None:
        return None
    account_ids = {int(account_id) for account_id in value.split(",") if account_id}
    return frozenset(account_ids)


def _visible_account_ids(account_ids: frozenset[int]) -> frozenset[int]:
    if not account_ids:
        return frozenset()

    conn = connect()
    placeholders = ",".join("?" * len(account_ids))
    rows = conn.execute(
        f"SELECT id FROM accounts WHERE hidden = 0 AND id IN ({placeholders})",
        tuple(sorted(account_ids)),
    ).fetchall()
    conn.close()
    return frozenset(int(row[0]) for row in rows)


def _build_transaction_filter(
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    accounts: str | None = None,
    category: str | None = None,
    q: str | None = None,
    tab: str | None = None,
) -> TransactionFilter:
    return TransactionFilter(
        from_date=_parse_date(from_date),
        to_date=_parse_date(to_date),
        account_ids=_parse_account_ids(accounts),
        category_prefix=category,
        search_query=q,
        tab=tab,
    )


@router.get("/meta")
async def meta():
    """Return metadata about available data."""
    conn = connect()
    cursor = conn.cursor()

    # Get accounts from accounts table
    account_rows = cursor.execute(
        "SELECT id, bank, display_name, iban FROM accounts WHERE hidden = 0 ORDER BY id"
    ).fetchall()
    accounts = [
        {
            "id": row[0],
            "bank": row[1],
            "display_name": row[2],
            "iban": row[3],
            "label": row[2] or f"{row[1]} #{row[0]}",  # Display name or fallback
        }
        for row in account_rows
    ]

    # Get date range from transactions
    tx_date_range = cursor.execute(
        """
        SELECT MIN(t.date), MAX(t.date)
        FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE a.hidden = 0
        """
    ).fetchone()

    # Get date range from balance anchors
    anchor_date_range = cursor.execute(
        """
        SELECT MIN(ba.anchor_date), MAX(ba.anchor_date)
        FROM balance_anchors ba
        JOIN accounts a ON a.id = ba.account_id
        WHERE a.hidden = 0
        """
    ).fetchone()

    conn.close()

    # Combine date ranges (consider both transactions and anchors)
    min_dates = [d for d in [tx_date_range[0], anchor_date_range[0]] if d]
    max_dates = [d for d in [tx_date_range[1], anchor_date_range[1]] if d]

    return {
        "accounts": accounts,
        "min_date": min(min_dates) if min_dates else None,
        "max_date": max(max_dates) if max_dates else None,
    }


@router.get("/categories")
async def categories(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    q: str | None = Query(None),
):
    """Return distinct category paths for the current raw filter selection."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = categories_query(from_date=from_date, to_date=to_date, accounts=accounts, q=q)
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    return {
        "categories": [row[0] for row in rows],
    }


@router.get("/summary")
async def summary(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return expense/income summary."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = summary_query(
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    transactions = cursor.execute(sql, params).fetchall()
    conn.close()

    expenses = [t[0] for t in transactions if t[0] < 0]
    income = [t[0] for t in transactions if t[0] > 0]

    expense_total = sum(expenses) if expenses else 0
    income_total = sum(income) if income else 0

    return {
        "expense": {
            "total_cents": expense_total,
            "count": len(expenses),
        },
        "income": {
            "total_cents": income_total,
            "count": len(income),
        },
        "net_flow": income_total + expense_total,
    }


@router.get("/tree")
async def tree(
    tab: str = Query("expense"),
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return hierarchical category tree for treemap."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = tree_query(
        tab=tab,
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    # Build tree from categories
    tree_data = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))

    for row in rows:
        cat = row[0] or "uncategorized"
        merchant = row[1] or "unknown"
        amount = abs(row[2])

        parts = cat.split("/")
        level1 = parts[0] if parts else "uncategorized"
        level2 = parts[1] if len(parts) > 1 else "(uncategorized)"

        tree_data[level1][level2][merchant] += amount

    # Convert to tree structure
    children = []
    for l1, l2_data in sorted(tree_data.items()):
        l1_value = sum(sum(merchants.values()) for merchants in l2_data.values())
        l2_children = []
        for l2, merchants in sorted(l2_data.items()):
            l2_value = sum(merchants.values())
            l3_children = [
                {"name": m, "value": v}
                for m, v in sorted(merchants.items(), key=lambda x: x[1], reverse=True)
            ]
            l2_children.append({"name": l2, "value": l2_value, "children": l3_children})
        children.append({"name": l1, "value": l1_value, "children": l2_children})

    # Sort by value
    children.sort(key=lambda x: x["value"], reverse=True)

    return {"name": "root", "children": children}


@router.get("/pivot")
async def pivot(
    tab: str = Query("expense"),
    depth: str = Query("1"),
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return pivot table data."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = pivot_query(
        tab=tab,
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    # Group by category at specified depth
    depth_int = int(depth) if depth else 1
    cat_data = defaultdict(lambda: {"total": 0, "count": 0})

    for row in rows:
        cat = row[0] or "uncategorized"
        amount = abs(row[1])

        # Extract category at specified depth
        parts = cat.split("/")
        cat_key = "/".join(parts[:depth_int]) if len(parts) >= depth_int else cat

        cat_data[cat_key]["total"] += amount
        cat_data[cat_key]["count"] += 1

    # Calculate totals
    total_cents = sum(c["total"] for c in cat_data.values())
    total_count = sum(c["count"] for c in cat_data.values())

    # Build categories list
    categories = []
    for cat_key, data in sorted(cat_data.items(), key=lambda x: x[1]["total"], reverse=True):
        categories.append(
            {
                "category": cat_key,
                "txn_count": data["count"],
                "share": data["total"] / total_cents if total_cents > 0 else 0,
                "total_cents": data["total"],
                "weekly_avg_cents": data["total"] // 4,
                "monthly_avg_cents": data["total"],
                "yearly_avg_cents": data["total"] * 12,
            }
        )

    return {
        "count": total_count,
        "total_cents": total_cents,
        "categories": categories,
    }


@router.get("/cashflow")
async def cashflow(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return Sankey diagram data derived from filtered transactions."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = cashflow_query(
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    income_buckets = defaultdict(int)
    expense_buckets = defaultdict(int)

    for row in rows:
        bucket = category_bucket(row[0], category)
        amount = row[1]
        if amount > 0:
            income_buckets[bucket] += amount
        elif amount < 0:
            expense_buckets[bucket] += abs(amount)

    total_expense = sum(expense_buckets.values())

    visible_income = roll_up_top_buckets(income_buckets, 6, "other income")
    visible_expense = roll_up_top_buckets(expense_buckets, 8, "other expenses")

    def bucket_value(name: str, buckets: dict[str, int], visible_names: list[str]) -> int:
        if name not in visible_names:
            return 0
        if name.startswith("other "):
            return sum(
                value for bucket, value in buckets.items() if bucket not in visible_names[:-1]
            )
        return buckets[name]

    links = []
    for name in visible_income:
        value = bucket_value(name, income_buckets, visible_income)
        if value > 0:
            links.append({"source": f"{name} (in)", "target": "Budget", "value": value})

    for name in visible_expense:
        value = bucket_value(name, expense_buckets, visible_expense)
        if value > 0:
            links.append({"source": "Budget", "target": f"{name} (out)", "value": value})

    return {
        "total_expense": total_expense,
        "nodes": [{"name": link["source"]} for link in links]
        + [{"name": link["target"]} for link in links],
        "links": links,
    }


@router.get("/breakout")
async def breakout(
    granularity: str = Query("month"),
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return time-series breakout data."""
    conn = connect()
    cursor = conn.cursor()

    sql, params = breakout_query(
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    period_totals = defaultdict(lambda: defaultdict(int))
    bucket_totals = defaultdict(int)
    periods = set()
    income_total = 0
    expense_total = 0

    for row in rows:
        key = period_key(row[0], granularity)
        bucket = category_bucket(row[1], category)
        amount = row[2]
        period_totals[bucket][key] += amount
        bucket_totals[bucket] += abs(amount)
        periods.add(key)
        if amount > 0:
            income_total += amount
        elif amount < 0:
            expense_total += abs(amount)

    ordered_periods = sort_period_keys(list(periods), granularity)
    labels = [period_label(key, granularity) for key in ordered_periods]
    visible_buckets = roll_up_top_buckets(bucket_totals, 8, "other")

    categories = []
    for bucket_name in visible_buckets:
        values = []
        for key in ordered_periods:
            if bucket_name == "other":
                value = sum(
                    totals.get(key, 0)
                    for name, totals in period_totals.items()
                    if name not in visible_buckets[:-1]
                )
            else:
                value = period_totals[bucket_name].get(key, 0)
            values.append(value)
        categories.append({"name": bucket_name, "values": values})

    return {
        "periods": ordered_periods,
        "labels": labels,
        "income_total": income_total,
        "expense_total": expense_total,
        "categories": categories,
    }


@router.get("/activity")
async def activity(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return daily spending totals for the activity heatmap."""
    conn = connect()
    params: list = []
    conditions = []

    if from_date:
        conditions.append("date >= ?")
        params.append(from_date)
    if to_date:
        conditions.append("date <= ?")
        params.append(to_date)
    if accounts is not None:
        account_list = [a for a in accounts.split(",") if a]
        if account_list:
            placeholders = ",".join("?" * len(account_list))
            conditions.append(f"account_id IN ({placeholders})")
            params.extend(int(a) for a in account_list)
        else:
            conditions.append("1 = 0")
    if category:
        conditions.append("category LIKE ?")
        params.append(f"{category}%")
    if q:
        conditions.append("(raw_buchungstext LIKE ? OR payee LIKE ?)")
        params.append(f"%{q}%")
        params.append(f"%{q}%")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    if neutralize:
        # Group by group_id first to net out transfers, then aggregate by date
        sql = f"""
            SELECT date,
                   SUM(CASE WHEN net > 0 THEN net ELSE 0 END),
                   SUM(CASE WHEN net < 0 THEN ABS(net) ELSE 0 END)
            FROM (
                SELECT date, SUM(amount_cents) as net
                FROM transactions {where}
                GROUP BY group_id
                HAVING SUM(amount_cents) != 0
            )
            GROUP BY date ORDER BY date
        """
    else:
        sql = f"""
            SELECT date,
                   SUM(CASE WHEN amount_cents > 0 THEN amount_cents ELSE 0 END),
                   SUM(CASE WHEN amount_cents < 0 THEN ABS(amount_cents) ELSE 0 END)
            FROM transactions {where}
            GROUP BY date ORDER BY date
        """
    rows = conn.execute(sql, params).fetchall()
    conn.close()

    daily_income = {row[0]: row[1] for row in rows if row[1]}
    daily_expense = {row[0]: row[2] for row in rows if row[2]}
    return {
        "daily_income": daily_income,
        "daily_expense": daily_expense,
        "from": from_date,
        "to": to_date,
    }


@router.get("/heatmap")
async def heatmap(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
    granularity: str = Query("month"),
    depth: str = Query("1"),
):
    """Return heatmap data: category × period for expenses and income."""
    conn = connect()
    cursor = conn.cursor()
    sql, params = breakout_query(
        from_date=from_date,
        to_date=to_date,
        accounts=accounts,
        category=category,
        q=q,
        neutralize=neutralize,
    )
    rows = cursor.execute(sql, params).fetchall()
    conn.close()

    depth_int = None if depth == "*" else int(depth)
    expense_totals: dict = defaultdict(lambda: defaultdict(int))
    income_totals: dict = defaultdict(lambda: defaultdict(int))
    periods: set = set()

    for row in rows:
        amount = row[2]
        key = period_key(row[0], granularity)
        cat = row[1] or "uncategorized"
        if depth_int is not None:
            cat = "/".join(cat.split("/")[:depth_int])
        periods.add(key)
        if amount < 0:
            expense_totals[cat][key] += abs(amount)
        elif amount > 0:
            income_totals[cat][key] += amount

    ordered_periods = sort_period_keys(list(periods), granularity)
    labels = [period_label(k, granularity) for k in ordered_periods]

    def build_section(totals_dict: dict) -> dict:
        cats = [
            {"name": name, "values": [totals_dict[name].get(k, 0) for k in ordered_periods]}
            for name in sorted(totals_dict.keys())
        ]
        global_max = max((v for c in cats for v in c["values"]), default=0)
        return {"categories": cats, "global_max": global_max}

    return {
        "periods": ordered_periods,
        "labels": labels,
        "expense": build_section(expense_totals),
        "income": build_section(income_totals),
    }


@router.get("/report", response_class=PlainTextResponse)
async def report(
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
    granularity: str = Query("month"),
    depth: str = Query("1"),
    show_expenses: bool = Query(True),
    show_income: bool = Query(False),
):
    """Return plain text financial report."""
    filters = _build_transaction_filter(
        from_date=from_date, to_date=to_date, accounts=accounts, category=category, q=q
    )
    report_text = generate_report_text(filters, neutralize=neutralize)
    pivot_text = generate_pivot_text(
        filters,
        granularity=granularity,
        depth=depth,
        show_expenses=show_expenses,
        show_income=show_income,
        neutralize=neutralize,
    )
    return report_text + pivot_text


@router.get("/transactions")
async def transactions(
    tab: str = Query(None),
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
    accounts: str = Query(None),
    neutralize: bool = Query(True),
    category: str | None = Query(None),
    q: str | None = Query(None),
):
    """Return filtered transaction list using the shared domain filter logic."""
    filtered = list_transactions(
        filters=_build_transaction_filter(
            from_date=from_date,
            to_date=to_date,
            accounts=accounts,
            category=category,
            q=q,
            tab=tab,
        ),
        limit=None,
        neutralize=neutralize,
    )

    # Map to frontend format
    txns = [
        {
            "fp": tx.fingerprint,
            "booking_date": tx.date.isoformat(),
            "account_id": tx.account_id,
            "account": tx.account_name or f"Account #{tx.account_id}",
            "account_number": tx.account_number or "",
            "subaccount": tx.subaccount_type or "",
            "description": tx.payee,
            "merchant": tx.payee or "",
            "transaction_type": tx.transaction_type,
            "category": tx.category or "uncategorized",
            "classification_rule": tx.classification_rule,
            "amount_cents": tx.amount_cents,
            "raw_description": tx.raw_buchungstext or "",
            "entry_count": tx.entry_count,  # For UI badge on grouped entries
            "group_id": tx.group_id,  # For expandable detail view
        }
        for tx in filtered
    ]

    total_cents = sum(t["amount_cents"] for t in txns)

    return {
        "count": len(txns),
        "total_cents": total_cents,
        "balance": _balance_at_period_end(accounts, to_date),
        "transactions": txns,
    }


def _balance_at_period_end(accounts: str | None, to_date: str | None) -> dict | None:
    """Sum the anchored balances of the selected accounts at the end of the period.

    Uses the central projection (anchors plus bookings), independent of the
    category and search filters. Accounts without any anchor are left out.
    """
    from datetime import date as _date

    from penny.accounts import get_account_balance_at_date

    account_ids = _parse_account_ids(accounts)
    if not account_ids:
        return None
    end = _date.fromisoformat(to_date) if to_date else _date.today()
    total, included = 0, 0
    for account_id in sorted(_visible_account_ids(account_ids)):
        result = get_account_balance_at_date(account_id, end)
        if result is None:
            continue
        total += result[0]
        included += 1
    if not included:
        return None
    return {"cents": total, "date": end.isoformat(), "accounts": included}


@router.get("/account_value_history")
async def account_value_history(
    accounts: str = Query(...),
    from_date: str = Query(None, alias="from"),
    to_date: str = Query(None, alias="to"),
):
    """Return account balance history with anchor-based projection.

    Math model:
    1. Get RAW (unneutralized) transactions for full history per account.
    2. Bucket them to a daily saldo (net change per day).
    3. Sort anchors by date and keep only the last-added anchor per day.
    4. Walk anchors backward to detect deltas and fill dates before the first anchor.
    5. Walk anchors forward to build the displayed balance series, resetting to each
       anchor when it is reached.
    """
    # Parse and validate accounts
    account_ids = _parse_account_ids(accounts)
    if not account_ids:
        return {"error": "No accounts specified"}
    account_ids = _visible_account_ids(account_ids)
    if not account_ids:
        return {
            "account_ids": [],
            "balance_snapshots": [],
            "value_points": [],
            "inconsistencies": [],
        }

    # Get all balance anchors for these accounts from balance_anchors table
    conn = connect()
    placeholders = ",".join("?" * len(account_ids))
    rows = conn.execute(
        f"""
        SELECT account_id, anchor_date, balance_cents
        FROM balance_anchors
        WHERE account_id IN ({placeholders})
        ORDER BY account_id, anchor_date
        """,
        list(account_ids),
    ).fetchall()
    conn.close()

    all_snapshots = [
        {
            "account_id": row["account_id"],
            "date": row["anchor_date"],
            "balance_cents": row["balance_cents"],
        }
        for row in rows
    ]

    # Sort snapshots by account and date
    all_snapshots.sort(key=lambda x: (x["account_id"], x["date"]))
    visible_snapshots = all_snapshots
    if from_date or to_date:
        from_date_str = from_date or ""
        to_date_str = to_date or "9999-12-31"
        visible_snapshots = [
            snapshot
            for snapshot in all_snapshots
            if from_date_str <= snapshot["date"] <= to_date_str
        ]

    # Get RAW transactions for FULL history (no neutralization, no date filter)
    filters = TransactionFilter(
        account_ids=account_ids,
        # NO from_date/to_date - we need the full history!
    )

    transactions = list_transactions(
        filters=filters,
        limit=None,
        neutralize=False,  # RAW transactions only
    )

    # Build DataFrame and aggregate to DAILY saldo per account
    if transactions:
        tx_data = [
            {
                "date": tx.date.isoformat(),
                "account_id": tx.account_id,
                "amount_cents": tx.amount_cents,
            }
            for tx in transactions
            if tx.subaccount_type not in NON_CASH_SUBACCOUNTS
        ]
        df = pd.DataFrame(tx_data)
    else:
        # No transactions - create empty DataFrame for balance-only accounts
        df = pd.DataFrame(columns=["date", "account_id", "amount_cents"])

    # Group by account and date, sum amounts to get daily saldo
    daily_saldo = df.groupby(["account_id", "date"])["amount_cents"].sum().reset_index()
    daily_saldo.columns = ["account_id", "date", "saldo"]

    # Create per-account balance histories
    account_balances = {}  # {account_id: {date: balance}}
    inconsistencies = []

    for acc_id in account_ids:
        # Get snapshots for this account
        acc_snapshots = [s for s in all_snapshots if s["account_id"] == acc_id]
        acc_snapshots.sort(key=lambda x: x["date"])

        # Get daily saldo for this account
        acc_saldo = daily_saldo[daily_saldo["account_id"] == acc_id].copy()
        acc_saldo = acc_saldo.set_index("date")["saldo"].to_dict()

        if not acc_snapshots:
            # No anchors - can't compute balances
            continue

        # Get full date range including transactions, anchors, AND requested range
        acc_df = df[df["account_id"] == acc_id]
        tx_dates = list(acc_df["date"]) if not acc_df.empty else []
        anchor_dates_list = [s["date"] for s in acc_snapshots]
        all_relevant_dates = tx_dates + anchor_dates_list

        # Include requested date range for balance-only accounts
        # This ensures we can project the balance into the visible range
        if from_date:
            all_relevant_dates.append(from_date)
        if to_date:
            all_relevant_dates.append(to_date)

        if not all_relevant_dates:
            continue

        min_date = min(all_relevant_dates)
        max_date = max(all_relevant_dates)

        # Create full date range (add 1 day for good measure)
        date_range = pd.date_range(start=min_date, end=max_date, freq="D") + pd.Timedelta(days=1)
        date_strs = [d.strftime("%Y-%m-%d") for d in date_range]

        balances, backward_deltas, _normalized_anchors = build_balance_series(
            date_strs,
            acc_saldo,
            acc_snapshots,
        )

        inconsistencies.extend({"account_id": acc_id, **delta} for delta in backward_deltas)
        account_balances[acc_id] = balances

    # Combine all accounts into total balance per day
    # Get union of all dates
    all_dates = set()
    for balances in account_balances.values():
        all_dates.update(balances.keys())

    all_dates = sorted(all_dates)

    # Calculate total balance per day
    # Track last known balance per account to carry forward for missing dates
    value_points = []
    anchor_dates = {s["date"] for s in all_snapshots}
    last_known_per_account: dict[int, int] = {acc_id: 0 for acc_id in account_ids}

    for date_str in all_dates:
        total_balance = 0
        for acc_id in account_ids:
            acc_balances = account_balances.get(acc_id, {})
            if date_str in acc_balances:
                last_known_per_account[acc_id] = acc_balances[date_str]
            total_balance += last_known_per_account[acc_id]

        value_points.append(
            {
                "date": date_str,
                "total_balance": total_balance,
                "is_anchor": date_str in anchor_dates,
            }
        )

    # Filter to requested date range (for display only - math uses full range)
    if from_date or to_date:
        from_date_str = from_date if from_date else value_points[0]["date"]
        to_date_str = to_date if to_date else value_points[-1]["date"]
        value_points = [vp for vp in value_points if from_date_str <= vp["date"] <= to_date_str]
        # Also filter all_dates for column data
        all_dates = [d for d in all_dates if from_date_str <= d <= to_date_str]

        # Extend to to_date for forward extrapolation (date-picker-first)
        # If user selects "2026", show full year with flat line for future months
        if to_date_str and all_dates and to_date_str > all_dates[-1]:
            last_date = pd.Timestamp(all_dates[-1])
            end_date = pd.Timestamp(to_date_str)
            extra_dates = pd.date_range(
                start=last_date + pd.Timedelta(days=1), end=end_date, freq="D"
            )
            # Carry forward the last known total balance for extrapolated dates
            last_total = value_points[-1]["total_balance"] if value_points else 0
            for d in extra_dates:
                date_str = d.strftime("%Y-%m-%d")
                all_dates.append(date_str)
                value_points.append(
                    {
                        "date": date_str,
                        "total_balance": last_total,
                        "is_anchor": False,
                    }
                )

    # Build column-wise account balance arrays (for stacked chart)
    # Each account gets an array of balances aligned with all_dates
    # For dates beyond the account's transaction range, carry forward the last known balance
    account_columns: dict[int, list[int]] = {}
    for acc_id in account_ids:
        acc_balances = account_balances.get(acc_id, {})
        column = []
        last_known_balance = 0
        for d in all_dates:
            if d in acc_balances:
                last_known_balance = acc_balances[d]
            column.append(last_known_balance)
        account_columns[acc_id] = column

    # Get account names for legend
    account_names: dict[int, str] = {}
    conn = connect()
    for acc_id in account_ids:
        row = conn.execute(
            "SELECT display_name, bank FROM accounts WHERE id = ?", (acc_id,)
        ).fetchone()
        if row:
            account_names[acc_id] = row[0] or f"{row[1]} #{acc_id}"
        else:
            account_names[acc_id] = f"Account #{acc_id}"
    conn.close()

    # Find today's index in the dates array for future overlay
    from datetime import date

    today_str = date.today().isoformat()
    today_idx = None
    for i, d in enumerate(all_dates):
        if d > today_str:
            today_idx = i
            break

    return {
        "account_ids": list(account_ids),
        "balance_snapshots": visible_snapshots,
        "value_points": value_points,
        "inconsistencies": inconsistencies,
        # Column-wise data for stacked chart
        "dates": all_dates,
        "account_columns": {str(k): v for k, v in account_columns.items()},
        "account_names": {str(k): v for k, v in account_names.items()},
        # Index where future starts (dates[today_idx] > today), null if no future dates
        "today_idx": today_idx,
    }
