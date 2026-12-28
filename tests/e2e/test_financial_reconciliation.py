"""Financial reconciliation against a hand-calculated golden dataset (penny-qzg).

The expected cents in tests/fixtures/golden/expected.json were calculated by hand
(see the README beside it), not captured from Penny output. Every check goes through
the production boundaries: REST import, rules run and report endpoints.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from penny.accounts import get_account_balance_at_date, list_accounts
from penny.server import app
from penny.vault import VaultConfig
from tests.snapshot import capture_state

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "golden"
EXPECTED = json.loads((GOLDEN / "expected.json").read_text())
STATEMENTS = [
    "umsaetze_1000000001_20260131-1200.csv",
    "umsaetze_1000000001_20260215-1200.csv",
    "20260131-20000002-umsatz-camt52v8.CSV",
    "20260228-20000002-umsatz-camt52v8.CSV",
]
ACCOUNT_KEYS = {"A": "comdirect:1000000001", "B": "sparkasse:20000002"}
SCOPES = {"AB": ("A", "B"), "A": ("A",), "B": ("B",)}


def _post_file(client: TestClient, name: str, content: bytes, *, expect: int = 200):
    response = client.post("/api/import", files={"file": (name, content)})
    assert response.status_code == expect, response.text


@pytest.fixture
def golden(fresh_runtime) -> dict:
    """Import the golden statements, rules and balances through the production paths."""
    VaultConfig(fresh_runtime.vault_dir).initialize()
    client = TestClient(app)
    for name in STATEMENTS:
        _post_file(client, name, (GOLDEN / name).read_bytes())
    _post_file(client, "rules.py", (GOLDEN / "rules.py").read_bytes())
    assert client.post("/api/rules/run").status_code == 200  # classification + transfer links
    _post_file(client, "balances.tsv", (GOLDEN / "balances.tsv").read_bytes())
    ids = {a.bank: a.id for a in list_accounts(include_hidden=True)}
    return {
        "client": client,
        "ids": {"A": ids["comdirect"], "B": ids["sparkasse"]},
    }


def params(golden, period: str, scope: str, *, neutralize: bool, **extra) -> dict:
    start, end = EXPECTED["periods"][period]
    return {
        "from": start,
        "to": end,
        "accounts": ",".join(str(golden["ids"][k]) for k in SCOPES[scope]),
        "neutralize": str(neutralize).lower(),
        **extra,
    }


def summary(golden, period, scope, *, neutralize, **extra) -> dict:
    response = golden["client"].get(
        "/api/summary", params=params(golden, period, scope, neutralize=neutralize, **extra)
    )
    assert response.status_code == 200, response.text
    return response.json()


def transactions(golden, period, scope, *, neutralize, **extra) -> dict:
    response = golden["client"].get(
        "/api/transactions", params=params(golden, period, scope, neutralize=neutralize, **extra)
    )
    assert response.status_code == 200, response.text
    return response.json()


def pivot(golden, period, scope, tab, *, neutralize, depth="1") -> dict:
    response = golden["client"].get(
        "/api/pivot",
        params=params(golden, period, scope, neutralize=neutralize, tab=tab, depth=depth),
    )
    assert response.status_code == 200, response.text
    return {c["category"]: c["total_cents"] for c in response.json()["categories"]}


def cases(kind: str):
    return [(period, scope) for period, scopes in EXPECTED[kind].items() for scope in scopes]


# --- the hand calculation itself -----------------------------------------------------------


def test_hand_calculated_totals_agree_with_the_row_table():
    """Guards the expectations: raw totals follow from the rows, independent of Penny."""
    for period, (start, end) in EXPECTED["periods"].items():
        for scope, accounts in SCOPES.items():
            rows = [
                cents
                for _id, acct, day, cents, _cat in EXPECTED["rows"]
                if acct in accounts and start <= day <= end
            ]
            want = EXPECTED["raw"][period][scope]
            assert sum(c for c in rows if c > 0) == want["income"][0]
            assert sum(1 for c in rows if c > 0) == want["income"][1]
            assert sum(c for c in rows if c < 0) == want["expense"][0]
            assert sum(1 for c in rows if c < 0) == want["expense"][1]
            assert sum(rows) == want["net"]
    assert (
        EXPECTED["raw"]["jan"]["AB"]["net"] + EXPECTED["raw"]["feb"]["AB"]["net"]
        == (EXPECTED["raw"]["both"]["AB"]["net"])
    )


# --- projection content -------------------------------------------------------------------


def test_register_distinguishes_matched_and_default_bookings(golden):
    rows = transactions(golden, "jan", "A", neutralize=False)["transactions"]
    by_date = {row["booking_date"]: row for row in rows}
    salary = by_date["2026-01-03"]
    assert salary["classification_rule"] == "salary"
    assert salary["merchant"] == "Employer"
    assert "Salary January Ref. SAL-01/1" in salary["raw_description"]
    other = by_date["2026-01-20"]
    assert other["classification_rule"] == "(default)"
    assert other["transaction_type"] == "Lastschrift / Belastung"
    assert "Misc purchase Ref. MYS-0120/1" in other["raw_description"]


def test_stored_rows_match_hand_table_exactly_once(golden):
    """Overlapping exports store each row once; classification matches the hand table."""
    state = capture_state(
        from_date=date(2026, 1, 1), to_date=date(2026, 12, 31), balance_date=date(2026, 3, 1)
    )
    stored = sorted(
        (t["account"], t["date"], t["amount_cents"], t["category"])
        for t in state["transactions"].values()
    )
    expected = sorted(
        (ACCOUNT_KEYS[acct], day, cents, category)
        for _id, acct, day, cents, category in EXPECTED["rows"]
    )
    assert stored == expected
    assert len(state["transfer_groups"]) == 1  # a06 + b03


# --- totals --------------------------------------------------------------------------------


@pytest.mark.parametrize(("period", "scope"), cases("raw"))
def test_raw_summary_matches_hand_calculation(golden, period, scope):
    want = EXPECTED["raw"][period][scope]
    got = summary(golden, period, scope, neutralize=False)
    assert (got["income"]["total_cents"], got["income"]["count"]) == tuple(want["income"])
    assert (got["expense"]["total_cents"], got["expense"]["count"]) == tuple(want["expense"])
    assert got["net_flow"] == want["net"]


@pytest.mark.parametrize(("period", "scope"), cases("neutralized"))
def test_neutralized_summary_matches_hand_calculation(golden, period, scope):
    want = EXPECTED["neutralized"][period][scope]
    got = summary(golden, period, scope, neutralize=True)
    assert (got["income"]["total_cents"], got["income"]["count"]) == tuple(want["income"])
    assert (got["expense"]["total_cents"], got["expense"]["count"]) == tuple(want["expense"])
    assert got["net_flow"] == want["net"]


@pytest.mark.parametrize("neutralize", [False, True])
@pytest.mark.parametrize(("period", "scope"), cases("raw"))
def test_every_surface_agrees_on_net_cash_flow(golden, period, scope, neutralize):
    """Same scope on every endpoint: summary, transaction list and pivots reconcile."""
    kind = "neutralized" if neutralize else "raw"
    want_net = EXPECTED[kind].get(period, {}).get(scope, EXPECTED["raw"][period][scope])["net"]

    summed = summary(golden, period, scope, neutralize=neutralize)
    listed = transactions(golden, period, scope, neutralize=neutralize)

    assert summed["income"]["total_cents"] + summed["expense"]["total_cents"] == summed["net_flow"]
    assert summed["net_flow"] == want_net
    assert listed["total_cents"] == want_net, "transaction list total differs from summary"
    assert sum(t["amount_cents"] for t in listed["transactions"]) == listed["total_cents"]

    expense_pivot = pivot(golden, period, scope, "expense", neutralize=neutralize)
    income_pivot = pivot(golden, period, scope, "income", neutralize=neutralize)
    assert sum(expense_pivot.values()) == -summed["expense"]["total_cents"]
    assert sum(income_pivot.values()) == summed["income"]["total_cents"]


@pytest.mark.parametrize("neutralize", [False, True])
@pytest.mark.parametrize("scope", ["AB", "A", "B"])
def test_adjacent_months_sum_to_the_combined_period(golden, scope, neutralize):
    jan = summary(golden, "jan", scope, neutralize=neutralize)
    feb = summary(golden, "feb", scope, neutralize=neutralize)
    both = summary(golden, "both", scope, neutralize=neutralize)
    if scope == "AB" and neutralize:
        # The only transfer pair lies inside January, so months add up exactly.
        pass
    assert jan["net_flow"] + feb["net_flow"] == both["net_flow"]
    assert jan["income"]["count"] + feb["income"]["count"] == both["income"]["count"]
    assert jan["expense"]["count"] + feb["expense"]["count"] == both["expense"]["count"]


def test_period_boundary_rows_belong_to_exactly_one_month(golden):
    jan = {t["fp"] for t in transactions(golden, "jan", "AB", neutralize=False)["transactions"]}
    feb = {t["fp"] for t in transactions(golden, "feb", "AB", neutralize=False)["transactions"]}
    both = {t["fp"] for t in transactions(golden, "both", "AB", neutralize=False)["transactions"]}
    assert jan.isdisjoint(feb)
    assert jan | feb == both
    assert len(both) == len(EXPECTED["rows"])


# --- pivots and filters --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "period", "tab"),
    [
        ("jan_expense_AB", "jan", "expense"),
        ("jan_income_AB", "jan", "income"),
        ("feb_expense_AB", "feb", "expense"),
        ("feb_income_AB", "feb", "income"),
    ],
)
def test_neutralized_pivot_partitions_match_hand_calculation(golden, key, period, tab):
    got = pivot(golden, period, "AB", tab, neutralize=True)
    assert got == EXPECTED["pivot_neutralized_depth1"][key]


def test_raw_pivot_keeps_transfer_legs_visible(golden):
    got = pivot(golden, "jan", "AB", "expense", neutralize=False)
    assert got == EXPECTED["pivot_raw_depth1"]["jan_expense_AB"]


def test_category_and_search_filters(golden):
    f = EXPECTED["filters"]
    jan_food = summary(golden, "jan", "AB", neutralize=True, category="food/")
    assert jan_food["net_flow"] == f["jan_category_food_AB_net"]
    feb_food = summary(golden, "feb", "AB", neutralize=True, category="food/")
    assert feb_food["net_flow"] == f["feb_category_food_AB_net"]
    searched = transactions(golden, "jan", "AB", neutralize=False, q="grocery")
    assert searched["total_cents"] == f["jan_search_grocery_AB_net"]
    assert (
        summary(golden, "jan", "AB", neutralize=False, q="grocery")["net_flow"]
        == (f["jan_search_grocery_AB_net"])
    )


# --- transfers -----------------------------------------------------------------------------


def test_transfer_scope(golden):
    """Raw legs are visible per account; neutralizing both removes equal inflow and outflow."""
    f = EXPECTED["filters"]
    assert (
        summary(golden, "jan", "A", neutralize=False, category="transfer/")["net_flow"]
        == (f["jan_transfer_A_raw"])
    )
    assert (
        summary(golden, "jan", "B", neutralize=False, category="transfer/")["net_flow"]
        == (f["jan_transfer_B_raw"])
    )

    both_raw = summary(golden, "jan", "AB", neutralize=False)
    both_neutral = summary(golden, "jan", "AB", neutralize=True)
    assert both_raw["income"]["total_cents"] - both_neutral["income"]["total_cents"] == 5000
    assert both_neutral["expense"]["total_cents"] - both_raw["expense"]["total_cents"] == 5000
    assert both_raw["net_flow"] == both_neutral["net_flow"]


@pytest.mark.parametrize("scope", ["A", "B"])
def test_single_account_neutralization_keeps_out_of_scope_transfer_leg(golden, scope):
    """Documented behaviour: the counterpart is outside the scope, so the leg stays."""
    want = EXPECTED["neutralized"]["jan"][scope]
    got = summary(golden, "jan", scope, neutralize=True)
    assert got["net_flow"] == want["net"]
    assert transactions(golden, "jan", scope, neutralize=True)["total_cents"] == want["net"]


# --- reports -------------------------------------------------------------------------------


def test_text_report_states_the_hand_calculated_totals(golden):
    response = golden["client"].get(
        "/api/report", params=params(golden, "jan", "AB", neutralize=True)
    )
    assert response.status_code == 200
    assert "1.141,99 EUR" in response.text  # expenses 114199
    assert "3.300,00 EUR" in response.text  # income 330000


# --- balances ------------------------------------------------------------------------------


def history(golden, scope: str) -> dict:
    ids = ",".join(str(golden["ids"][k]) for k in SCOPES[scope])
    response = golden["client"].get(
        "/api/account_value_history",
        params={"accounts": ids, "from": "2025-12-31", "to": "2026-03-01"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_balance_gap_is_reported_for_account_a_only(golden):
    gaps_a = history(golden, "A")["inconsistencies"]
    assert len(gaps_a) == 1
    gap = gaps_a[0]
    assert gap["date"] == "2025-12-31"
    assert gap["anchor_balance"] == EXPECTED["balances"]["A"]["opening"][1]
    assert abs(gap["delta_cents"]) == EXPECTED["balances"]["A"]["discrepancy_cents"]
    # Projecting the recorded closing balance back over A's raw movements.
    assert gap["projected_balance"] == (
        EXPECTED["balances"]["A"]["recorded_closing"][1] - EXPECTED["raw"]["both"]["A"]["net"]
    )
    assert history(golden, "B")["inconsistencies"] == []


def test_projected_balances_use_raw_movements_including_transfer_legs(golden):
    """Neutralization is a reporting view; raw balance movements still include a06/b03."""
    closing_b = get_account_balance_at_date(golden["ids"]["B"], date(2026, 2, 25))
    assert closing_b is not None
    assert closing_b[0] == EXPECTED["balances"]["B"]["recorded_closing"][1]
    opening_plus_raw = EXPECTED["balances"]["A"]["opening"][1] + EXPECTED["raw"]["both"]["A"]["net"]
    assert opening_plus_raw == EXPECTED["balances"]["A"]["projected_closing"]


def test_reconciliation_against_an_anchor(fresh_runtime):
    """10000 opening, +3000 and -1250, recorded closing 11700: projected 11750, gap 50."""
    VaultConfig(fresh_runtime.vault_dir).initialize()
    client = TestClient(app)
    csv = (
        ";\n"
        '"Umsätze Girokonto";"Zeitraum: 01.03.2026 - 31.03.2026";\n'
        "\n"
        '"Buchungstag";"Wertstellung (Valuta)";"Vorgang";"Buchungstext";"Umsatz in EUR";\n'
        '"05.03.2026";"05.03.2026";"Gutschrift";"Auftraggeber: Payer Buchungstext: In Ref. IN/1";"30,00";\n'
        '"06.03.2026";"06.03.2026";"Lastschrift / Belastung";"Auftraggeber: Shop Buchungstext: Out Ref. OUT/1";"-12,50";\n'
    ).encode()
    _post_file(client, "umsaetze_3000000003_20260331-1200.csv", csv)
    opening_only = (
        b"account\tdate\tbalance_cents\tnote\ncomdirect/3000000003\t2026-03-01\t10000\topening\n"
    )
    _post_file(client, "opening.tsv", opening_only)
    account = next(a for a in list_accounts(include_hidden=True) if a.bank == "comdirect")

    projected = get_account_balance_at_date(account.id, date(2026, 3, 31))
    assert projected is not None
    assert projected[0] == 11750

    closing = (
        b"account\tdate\tbalance_cents\tnote\ncomdirect/3000000003\t2026-03-31\t11700\tclosing\n"
    )
    _post_file(client, "closing.tsv", closing)
    response = client.get(
        "/api/account_value_history",
        params={"accounts": str(account.id), "from": "2026-03-01", "to": "2026-03-31"},
    )
    gaps = response.json()["inconsistencies"]
    assert [abs(g["delta_cents"]) for g in gaps] == [50]


# --- restart ------------------------------------------------------------------------------


def test_removing_transfer_predicate_restores_both_legs(fresh_runtime):
    VaultConfig(fresh_runtime.vault_dir).initialize()
    client = TestClient(app)
    for name in (STATEMENTS[0], STATEMENTS[2]):
        _post_file(client, name, (GOLDEN / name).read_bytes())
    scope = {"balance_date": date(2026, 3, 1)}
    assert len(capture_state(**scope)["transfer_groups"]) == 1
    rules = b'from penny.classify import rule\n@rule("Review")\ndef all_rows(tx): return True\n'
    _post_file(client, "rules.py", rules)
    live = capture_state(**scope)
    assert live["transfer_groups"] == {}
    assert live["totals"]["neutralized"] == live["totals"]["raw"]
    assert client.post("/api/rebuild").is_success
    assert capture_state(**scope) == live


def test_neutralized_totals_survive_a_rebuild(golden):
    """A restarted vault must report the same neutralized totals as the live one."""
    from penny.vault import replay_vault

    want = EXPECTED["neutralized"]["jan"]["AB"]
    before = summary(golden, "jan", "AB", neutralize=True)
    assert before["net_flow"] == want["net"]
    assert before["expense"]["total_cents"] == want["expense"][0]

    replay_vault(VaultConfig())

    after = summary(golden, "jan", "AB", neutralize=True)
    assert after["income"]["total_cents"] == want["income"][0], "transfer pair no longer netted"
    assert after["expense"]["total_cents"] == want["expense"][0]
    assert after["net_flow"] == want["net"]
