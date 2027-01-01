"""Balances from paginated Comdirect exports, end to end, with synthetic data.

Regression for a real case: an export split into two pages, where page 2 had only
the Visa balance, overwrote the account balance with the Visa balance alone. Also
covers bookings on the export day and depot rows, which are not cash.
"""

from __future__ import annotations

import os
import random
from contextlib import ExitStack
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test

from penny.accounts import list_accounts
from penny.db import connect
from penny.server import app
from penny.transactions import list_transactions
from penny.vault import VaultConfig
from penny.vault.replay import replay_vault
from tests.e2e.test_stateful_histories import isolated_runtime
from tests.fake_comdirect import CASH, FakeComdirect


@pytest.fixture
def client(fresh_runtime) -> TestClient:
    VaultConfig(fresh_runtime.vault_dir).initialize()
    return TestClient(app)


def upload(client: TestClient, name: str, content: bytes) -> None:
    response = client.post("/api/import", files={"file": (name, content)})
    # A byte-identical re-upload is reported as a duplicate; both are fine here.
    assert response.status_code in (200, 409), response.text


def anchors() -> dict[str, int]:
    with connect() as conn:
        rows = conn.execute("SELECT anchor_date, balance_cents FROM balance_anchors").fetchall()
    return {row[0]: row[1] for row in rows}


def current_balance(client: TestClient) -> int:
    (account,) = client.get("/api/accounts").json()["accounts"]
    return account["estimated_balance_cents"]


def busy_bank(days: int = 60, per_day: int = 3, seed: int = 7) -> FakeComdirect:
    rng = random.Random(seed)
    bank = FakeComdirect()
    for offset in range(days):
        day = bank.start + timedelta(days=offset)
        for _ in range(per_day):
            # Mostly card payments, so the Visa section runs over more pages than the giro
            sub = "visa" if rng.random() < 0.75 else "giro"
            bank.book(sub, day, rng.randint(-9_000, 6_000))
        if offset % 10 == 0:
            bank.book("depot", day, 5_000)  # a savings-plan purchase, not cash
    return bank


@pytest.mark.parametrize("order", ["in_order", "reversed", "with_duplicates"])
def test_paginated_export_keeps_every_subaccount_balance(client, order):
    bank = busy_bank()
    export_day = bank.start + timedelta(days=60)
    pages = bank.export(export_day, page_size=40)
    assert len(pages) >= 3
    # The last page repeats the Girokonto header but has no Girokonto balance
    last = pages[-1][1].decode()
    assert "Keine Umsätze vorhanden." in last
    assert last.count('"Neuer Kontostand"') < 2

    if order == "reversed":
        pages = pages[::-1]
    elif order == "with_duplicates":
        pages = pages + pages[:2] + pages[1:]
    for name, content in pages:
        upload(client, name, content)

    expected = bank.cash_balance(export_day - timedelta(days=1))
    assert anchors() == {(export_day - timedelta(days=1)).isoformat(): expected}
    assert current_balance(client) == bank.cash_balance(export_day)
    assert len(list_transactions(limit=None)) == len(bank.rows)


def test_export_day_bookings_are_not_counted_twice(client):
    bank = busy_bank(days=20)
    first = bank.start + timedelta(days=20)
    bank.book("giro", first, -1_234, early=True)
    bank.book("visa", first, -999, early=False)  # booked after the export was made
    for name, content in bank.export(first):
        upload(client, name, content)

    later = first + timedelta(days=5)
    for name, content in bank.export(later, since=first - timedelta(days=3)):
        upload(client, name, content)

    assert anchors() == {
        (first - timedelta(days=1)).isoformat(): bank.cash_balance(first - timedelta(days=1)),
        (later - timedelta(days=1)).isoformat(): bank.cash_balance(later - timedelta(days=1)),
    }
    assert current_balance(client) == bank.cash_balance(later)


def test_depot_rows_do_not_move_the_cash_balance(client):
    bank = FakeComdirect()
    bank.book("giro", bank.start, -1_000)
    bank.book("visa", bank.start, -500)  # a section without rows prints no balance
    bank.book("depot", bank.start + timedelta(days=1), 50_000)
    for name, content in bank.export(bank.start + timedelta(days=2)):
        upload(client, name, content)
    bank.book("depot", bank.start + timedelta(days=3), 50_000)
    bank.book("giro", bank.start + timedelta(days=3), -2_000)
    for name, content in bank.export(bank.start + timedelta(days=4)):
        upload(client, name, content)

    assert current_balance(client) == bank.cash_balance(bank.start + timedelta(days=4))


# --- property test: random histories of exports and re-imports ------------------------------


class ComdirectHistory(RuleBasedStateMachine):
    """Random exports (random windows, page sizes, page order, repeats) and rebuilds.

    After every step: each CSV anchor equals the bank's true cash balance for its
    date, the current estimate equals the true balance now, every row is stored
    exactly once, and a fresh replay of the vault gives the same anchors.
    """

    def __init__(self, root):
        super().__init__()
        self.stack = ExitStack()
        self.config = self.stack.enter_context(isolated_runtime(root))
        self.client = TestClient(app)
        self.stack.callback(self.client.close)
        self.bank = FakeComdirect()
        self.today = self.bank.start
        # Both cash sections have rows from day one, so the first export shows both
        # balances (a section without rows prints none: that balance is unknown).
        self.bank.book("giro", self.today, -100)
        self.bank.book("visa", self.today, -100)
        self.exported: list[tuple[str, bytes]] = []
        self.anchor_days: set[date] = set()
        self.last_export: date | None = None

    def teardown(self):
        self.stack.close()

    @rule(
        days=st.integers(1, 6),
        bookings=st.lists(
            st.tuples(st.sampled_from(("giro", "visa", "depot")), st.integers(-20_000, 20_000)),
            max_size=12,
        ),
        late=st.booleans(),
    )
    def time_passes(self, days, bookings, late):
        # Only future days get new rows: what an earlier export showed stays true.
        for i, (sub, cents) in enumerate(bookings):
            day = self.today + timedelta(days=1 + i % days)
            self.bank.book(sub, day, cents or 1)
        self.today += timedelta(days=days)
        self.bank.book("giro", self.today, -111)  # booked before the coming export
        if late:  # and something booked on that day after the export is made
            self.bank.book("visa", self.today, -777, early=False)

    @rule(data=st.data(), page_size=st.integers(1, 8), overlap=st.integers(0, 10))
    def export_and_import(self, data, page_size, overlap):
        since = self.bank.start
        if self.last_export is not None:
            # Generous windows: always reach back to (or before) the previous export
            since = max(self.bank.start, self.last_export - timedelta(days=overlap))
        # Known limit: the first page must hold all of a section's export-day rows
        # (real pages hold ~500 rows), else a later page's balance is off by the rest.
        busiest = max(
            sum(
                1
                for r in self.bank.visible(self.today, since)
                if r.day == self.today and r.subaccount == sub
            )
            for sub in CASH
        )
        page_size = max(page_size, busiest)
        pages = self.bank.export(self.today, since=since, page_size=page_size)
        order = data.draw(st.permutations(pages))
        for name, content in order:
            upload(self.client, name, content)
        self.exported += pages
        self.last_export = self.today
        if self.bank.visible(self.today, since):
            self.anchor_days.add(self.today - timedelta(days=1))

    @rule(data=st.data())
    def reimport_old_page(self, data):
        if self.exported:
            name, content = data.draw(st.sampled_from(self.exported))
            upload(self.client, name, content)

    @rule()
    def rebuild(self):
        assert self.client.post("/api/rebuild").is_success

    @invariant()
    def balances_match_the_bank(self):
        if self.last_export is None:
            return
        stored = anchors()
        for day, cents in stored.items():
            assert cents == self.bank.cash_balance(date.fromisoformat(day)), day
        shown = {r.ref for r in self.bank.visible(self.last_export, self.bank.start)}
        assert len(list_transactions(limit=None)) == len(shown)
        if stored and list_accounts():
            expected = sum(
                self.bank.opening[s]
                + sum(r.cents for r in self.bank.rows if r.subaccount == s and r.ref in shown)
                for s in CASH
            )
            assert current_balance(self.client) == expected

    @invariant()
    def replay_gives_the_same_anchors(self):
        live = anchors()
        with isolated_runtime(self.config.path.parent, self.config.path) as copy:
            replay_vault(copy)
            assert anchors() == live


def test_comdirect_histories(fresh_runtime):
    extended = os.getenv("PENNY_EXTENDED_HISTORIES") == "1"
    run_state_machine_as_test(
        lambda: ComdirectHistory(fresh_runtime.root_dir),
        settings=settings(
            max_examples=100 if extended else 15,
            stateful_step_count=30 if extended else 10,
            deadline=None,
        ),
    )


def test_subaccount_balances_are_independent_and_add_up(client):
    bank = busy_bank(days=30)
    export_day = bank.start + timedelta(days=30)
    for name, content in bank.export(export_day, page_size=25):
        upload(client, name, content)

    (account,) = client.get("/api/accounts").json()["accounts"]
    parts = {p["type"]: p["estimated_balance_cents"] for p in account["subaccount_balances"]}
    assert parts == {s: bank.balance(s, export_day) for s in CASH}
    assert sum(parts.values()) == account["estimated_balance_cents"]


def test_an_export_without_rows_still_moves_the_as_of_date(client):
    bank = FakeComdirect()
    bank.book("giro", bank.start, -100)
    bank.book("visa", bank.start, -100)
    first = bank.start + timedelta(days=3)
    for name, content in bank.export(first):
        upload(client, name, content)

    quiet = first + timedelta(days=200)  # nothing booked since: an idle account
    for name, content in bank.export(quiet, since=first):
        upload(client, name, content)

    (account,) = client.get("/api/accounts").json()["accounts"]
    assert account["up_to_date_as_of"] == quiet.isoformat()
    assert account["transaction_count"] == 2


def test_a_gap_between_exports_is_warned_and_can_be_dismissed_for_good(client):
    bank = FakeComdirect()
    bank.book("giro", bank.start, -100)
    bank.book("visa", bank.start, -100)
    january = bank.start + timedelta(days=30)
    for name, content in bank.export(january):
        upload(client, name, content)
    march, april = date(2026, 3, 1), date(2026, 4, 1)
    for name, content in bank.export(april, since=march):  # February never exported
        upload(client, name, content)

    (account,) = client.get("/api/accounts").json()["accounts"]
    gaps = [w for w in account["warnings"] if w["kind"] == "gap"]
    assert [(w["start"], w["end"]) for w in gaps] == [("2026-02-01", "2026-02-28")]

    wid = gaps[0]["id"]
    assert client.post(f"/api/accounts/{account['id']}/warnings/{wid}/acknowledge").is_success
    assert client.post("/api/rebuild").is_success  # dismissal lives in the vault
    (account,) = client.get("/api/accounts").json()["accounts"]
    assert all(w["id"] != wid for w in account["warnings"])


def test_contiguous_exports_have_no_gap_warning(client):
    bank = busy_bank(days=60)
    for day, since in [(20, None), (40, 18), (60, 39)]:
        export_day = bank.start + timedelta(days=day)
        start = bank.start + timedelta(days=since) if since else None
        for name, content in bank.export(export_day, since=start):
            upload(client, name, content)
    (account,) = client.get("/api/accounts").json()["accounts"]
    assert [w for w in account["warnings"] if w["kind"] != "stale"] == []


def test_every_view_reports_the_same_balance(client):
    """Card, transactions list and balance chart read one balance computation."""
    bank = busy_bank(days=30)
    export_day = bank.start + timedelta(days=30)
    for name, content in bank.export(export_day, page_size=25):
        upload(client, name, content)

    (account,) = client.get("/api/accounts").json()["accounts"]
    day = (export_day - timedelta(days=1)).isoformat()
    expected = bank.cash_balance(export_day)
    assert account["estimated_balance_cents"] == expected

    listed = client.get(
        "/api/transactions", params={"accounts": account["id"], "from": "2000-01-01", "to": day}
    ).json()
    assert listed["balance"]["cents"] == expected

    history = client.get(
        "/api/account_value_history",
        params={"accounts": account["id"], "from": "2000-01-01", "to": day},
    ).json()
    assert history["value_points"][-1]["total_balance"] == expected
