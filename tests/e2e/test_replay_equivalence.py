"""Replay equivalence: a live projection must equal clean rebuilds of its vault."""

from __future__ import annotations

import copy
from datetime import date

import pytest

from penny.ingest import read_file_with_encoding
from penny.transactions import Transaction, generate_fingerprint
from penny.vault import (
    IngestRequest,
    VaultConfig,
    create_account,
    ingest_csv,
    replay_vault,
    store_transactions,
    update_account,
)
from tests.snapshot import assert_states_equal, capture_state, diff_states

BALANCE_DATE = date(2026, 4, 1)


def _scope() -> dict:
    return {
        "from_date": date(2026, 1, 1),
        "to_date": date(2026, 12, 31),
        "balance_date": BALANCE_DATE,
    }


def _tx(
    account_id: int, day: date, cents: int, payee: str, group: str | None = None
) -> Transaction:
    return Transaction(
        fingerprint=generate_fingerprint(account_id, "giro", day, cents, payee, None),
        account_id=account_id,
        subaccount_type="giro",
        date=day,
        payee=payee,
        memo="",
        amount_cents=cents,
        value_date=None,
        transaction_type="",
        reference=None,
        raw_buchungstext=payee,
        raw_row={},
        category="transfer/internal" if group else "misc",
        group_id=group,
    )


@pytest.fixture
def populated(fresh_runtime, fixture_dir) -> VaultConfig:
    """Two imported accounts, a rename, a manual account and a transfer pair."""
    config = VaultConfig(fresh_runtime.vault_dir)
    for name in (
        "umsaetze_1000000009_20260331-1354.csv",
        "20260401-12345678-umsatz-camt52v8.CSV",
    ):
        content = read_file_with_encoding(fixture_dir / name)
        ingest_csv(IngestRequest(filename=name, content=content), config=config)

    update_account(2, display_name="Renamed Giro", config=config)
    manual = create_account(bank="manual", display_name="Cash", config=config)
    store_transactions(
        [
            _tx(1, date(2026, 3, 5), -5000, "Umbuchung", group="grp-1"),
            _tx(2, date(2026, 3, 6), 5000, "Umbuchung", group="grp-1"),
            _tx(manual.id, date(2026, 3, 7), -700, "Bakery"),
        ],
        config=config,
    )
    return config


def test_populated_history_is_nonempty(populated):
    state = capture_state(**_scope())
    assert len(state["accounts"]) == 3
    assert len(state["transactions"]) >= 8
    assert len(state["transfer_groups"]) == 1
    assert state["anchors"]
    assert state["totals"]["raw"]["count"] == len(state["transactions"])
    # The 5000-cent transfer pair collapses: equal inflow and outflow vanish, net is unchanged.
    raw, neutral = state["totals"]["raw"], state["totals"]["neutralized"]
    assert raw["income_cents"] - neutral["income_cents"] == 5000
    assert neutral["expense_cents"] - raw["expense_cents"] == 5000
    assert neutral["net_cents"] == raw["net_cents"]


def test_two_consecutive_rebuilds_match_live_state(populated):
    live = capture_state(**_scope())

    replay_vault(populated)
    first = capture_state(**_scope())
    replay_vault(populated)
    second = capture_state(**_scope())

    # The duplicate-import index is not rebuilt by replay yet; phase 2 captures that
    # as a regression (penny-7o0) and phase 3 fixes it (penny-l3x).
    assert_states_equal(live, first, ignore_sections=frozenset({"import_hashes"}))
    assert_states_equal(first, second)


def test_capture_does_not_modify_projection(populated):
    before = capture_state(**_scope())
    capture_state(**_scope())
    assert_states_equal(before, capture_state(**_scope()))


def test_one_cent_drift_is_reported_with_key_field_and_values(populated):
    state = capture_state(**_scope())
    drifted = copy.deepcopy(state)
    account = next(iter(drifted["balances"]))
    original = drifted["balances"][account]["balance_cents"]
    assert original is not None
    drifted["balances"][account]["balance_cents"] = original + 1

    problems = diff_states(state, drifted)
    assert problems == [f"balances[{account}].balance_cents: {original} != {original + 1}"]
    with pytest.raises(AssertionError, match=r"balance_cents"):
        assert_states_equal(state, drifted)


def test_row_order_does_not_affect_comparison(populated):
    state = capture_state(**_scope())
    reordered = {section: dict(reversed(list(rows.items()))) for section, rows in state.items()}
    assert diff_states(state, reordered) == []
