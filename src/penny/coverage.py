"""Which periods an account's imported files cover, and where data may be missing.

Each imported file covers a date range: stated by the bank (Comdirect's
"Zeitraum") or inferred from its earliest row up to the export date (Sparkasse
CAMT). Days that no file covers are a gap. An inferred range cannot tell a gap
from a quiet period, so such gaps are only "possible".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

STALE_AFTER_DAYS = 45


@dataclass(frozen=True)
class Warning:
    id: str  # stable: dismissing it hides exactly this warning
    kind: str  # "gap" | "possible_gap" | "stale"
    message: str
    start: str | None = None
    end: str | None = None


def _fmt(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def account_warnings(
    conn: sqlite3.Connection, account_id: int, *, today: date | None = None
) -> list[Warning]:
    today = today or date.today()
    rows = conn.execute(
        """
        SELECT start_date, end_date, declared FROM account_exports
        WHERE account_id = ? AND start_date IS NOT NULL AND end_date IS NOT NULL
        ORDER BY start_date, end_date
        """,
        (account_id,),
    ).fetchall()
    warnings: list[Warning] = []
    covered_until: date | None = None
    for start_s, end_s, declared in rows:
        start, end = date.fromisoformat(start_s), date.fromisoformat(end_s)
        if covered_until is not None and start > covered_until + timedelta(days=1):
            first, last = covered_until + timedelta(days=1), start - timedelta(days=1)
            span = f"{_fmt(first)} – {_fmt(last)}"
            if declared:
                warnings.append(
                    Warning(
                        f"gap:{first}:{last}",
                        "gap",
                        f"No data for {span}. Export that period to fill it.",
                        str(first),
                        str(last),
                    )
                )
            else:
                warnings.append(
                    Warning(
                        f"gap:{first}:{last}",
                        "possible_gap",
                        f"Possibly missing {span}, or no bookings then. "
                        "Export that period to be sure.",
                        str(first),
                        str(last),
                    )
                )
        covered_until = end if covered_until is None else max(covered_until, end)

    if covered_until is not None and (today - covered_until).days > STALE_AFTER_DAYS:
        warnings.append(
            Warning(
                f"stale:{covered_until}",
                "stale",
                f"No export since {_fmt(covered_until)}. "
                f"Export from {_fmt(covered_until)} to today.",
                str(covered_until),
                None,
            )
        )

    dismissed = {
        row[0]
        for row in conn.execute(
            "SELECT warning_id FROM acknowledged_warnings WHERE account_id = ?", (account_id,)
        )
    }
    return [w for w in warnings if w.id not in dismissed]
