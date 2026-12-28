"""Fixed vault histories with explicit business outcomes (penny-7o0).

Each test asserts the expected result against the live projection first, then
again after replay, and finally checks replay equivalence. Tests go through the
production write paths (REST API and vault writers) on an isolated temporary vault.
"""

from __future__ import annotations

import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient

from penny.accounts import list_accounts
from penny.server import app
from penny.transactions import list_transactions
from penny.vault import (
    VaultConfig,
    bootstrap_application_state,
    create_account,
)
from penny.vault.ledger import Ledger
from penny.vault.rules import update_rules_and_apply
from tests.snapshot import assert_states_equal, capture_state
from tests.vault_builders import comdirect_filename, comdirect_statement

SCOPE = {
    "from_date": date(2026, 1, 1),
    "to_date": date(2026, 12, 31),
    "balance_date": date(2026, 4, 1),
}

X = ("05.01.2026", "Payee X", "-11,00")
Y = ("06.01.2026", "Payee Y", "-22,00")
Z = ("07.01.2026", "Payee Z", "-33,00")


@pytest.fixture
def client(fresh_runtime) -> TestClient:
    VaultConfig(fresh_runtime.vault_dir).initialize()
    return TestClient(app)


def upload(client: TestClient, name: str, content: bytes, expect: int = 200):
    response = client.post("/api/import", files={"file": (name, content)})
    assert response.status_code == expect, response.text
    return response


def payees(*, include_hidden: bool = True) -> list[str]:
    """Sorted payee list, one entry per stored row (multiplicity preserved)."""
    txs = list_transactions(limit=None, neutralize=False, include_hidden=include_hidden)
    return sorted(tx.payee for tx in txs)


def rebuild(client: TestClient) -> None:
    assert client.post("/api/rebuild").status_code == 200


def account_by_bank(bank: str):
    return next(a for a in list_accounts(include_hidden=True) if a.bank == bank)


def ledger_len(config_dir) -> int:
    return len(Ledger(config_dir).read_entries())


# --- controls (expected to pass on the baseline) ------------------------------------------


def test_control_overlapping_imports_without_toggles(client, fresh_runtime):
    upload(client, comdirect_filename("20260101-0001"), comdirect_statement([X, Y]))
    upload(client, comdirect_filename("20260201-0001"), comdirect_statement([Y, Z]))
    assert payees() == ["Payee X", "Payee Y", "Payee Z"]

    live = capture_state(**SCOPE)
    rebuild(client)
    assert payees() == ["Payee X", "Payee Y", "Payee Z"]
    assert_states_equal(live, capture_state(**SCOPE), ignore_sections=frozenset({"import_hashes"}))


# --- regressions: each asserts the intended invariant ------------------------------------


def test_overlapping_statements_disable_and_reenable(client):
    """A={X,Y}, B={Y,Z}; disabling A must leave exactly Y and Z, live and after restart."""
    upload(client, comdirect_filename("20260101-0001"), comdirect_statement([X, Y]))
    upload(client, comdirect_filename("20260201-0001"), comdirect_statement([Y, Z]))

    assert client.post("/api/imports/1/toggle").json()["enabled"] is False
    assert payees() == ["Payee Y", "Payee Z"], "live projection after disabling A"

    rebuild(client)
    assert payees() == ["Payee Y", "Payee Z"], "after restart"

    assert client.post("/api/imports/1/toggle").json()["enabled"] is True
    assert payees() == ["Payee X", "Payee Y", "Payee Z"], "live projection after re-enabling A"
    rebuild(client)
    assert payees() == ["Payee X", "Payee Y", "Payee Z"], "after restart"


def test_duplicate_retry_survives_rebuild(client, fresh_runtime):
    name = comdirect_filename("20260101-0001")
    content = comdirect_statement([X, Y])
    upload(client, name, content)

    first = upload(client, name, content, expect=409)
    assert "entry #1" in first.json()["detail"]

    rebuild(client)
    again = upload(client, name, content, expect=409)
    assert "entry #1" in again.json()["detail"]
    assert ledger_len(fresh_runtime.vault_dir) == 1  # the single ingest; retries add nothing
    assert payees() == ["Payee X", "Payee Y"]


def test_removing_earlier_account_source_keeps_later_account_identity(
    client, fresh_runtime, fixture_dir
):
    """A (comdirect) then B (sparkasse); B renamed and snapshotted; manual account added."""
    upload(client, comdirect_filename("20260101-0001"), comdirect_statement([X]))
    camt = "20260401-12345678-umsatz-camt52v8.CSV"
    upload(client, camt, (fixture_dir / camt).read_bytes())

    sparkasse = account_by_bank("sparkasse")
    client.patch(f"/api/accounts/{sparkasse.id}", params={"display_name": "Renamed Giro"})
    snap = client.post(
        f"/api/accounts/{sparkasse.id}/balance",
        json={"balance_cents": 123456, "balance_date": "2026-04-02"},
    )
    assert snap.status_code == 200, snap.text
    create_account(bank="manual", display_name="Cash", config=VaultConfig(fresh_runtime.vault_dir))
    rebuild(client)  # make the snapshot visible in the projection before the edit
    before = capture_state(**SCOPE)

    assert client.post("/api/imports/1/toggle").json()["enabled"] is False
    rebuild(client)

    after = capture_state(**SCOPE)
    assert after["accounts"]["sparkasse:12345678"]["display_name"] == "Renamed Giro"
    assert after["anchors"]["sparkasse:12345678@2026-04-02"]["balance_cents"] == 123456
    assert after["accounts"]["manual:manual:Cash"]["display_name"] == "Cash"
    assert after["accounts"]["manual:manual:Cash"]["hidden"] is False
    assert not any(t["account"].startswith("comdirect") for t in after["transactions"].values())
    assert before["transactions"].keys() >= after["transactions"].keys()


def test_hide_later_account_then_restore_source_hides_only_that_account(
    client, fresh_runtime, fixture_dir
):
    upload(client, comdirect_filename("20260101-0001"), comdirect_statement([X]))
    camt = "20260401-12345678-umsatz-camt52v8.CSV"
    upload(client, camt, (fixture_dir / camt).read_bytes())
    create_account(bank="manual", display_name="Cash", config=VaultConfig(fresh_runtime.vault_dir))

    client.post("/api/imports/1/toggle")  # disable A
    rebuild(client)
    sparkasse = account_by_bank("sparkasse")
    assert client.delete(f"/api/accounts/{sparkasse.id}").status_code == 200
    client.post("/api/imports/1/toggle")  # restore A
    rebuild(client)

    hidden = {k: v["hidden"] for k, v in capture_state(**SCOPE)["accounts"].items()}
    assert hidden == {
        "comdirect:1000000009": False,
        "sparkasse:12345678": True,
        "manual:manual:Cash": False,
    }


def test_copied_archive_uses_latest_ledger_rules_not_file_mtime(fresh_runtime, tmp_path):
    config = VaultConfig(fresh_runtime.vault_dir)
    config.initialize()
    client = TestClient(app)
    upload(client, comdirect_filename("20260101-0001"), comdirect_statement([X]))

    old = 'from penny.classify import contains, rule\n\n@rule("Old:Category")\ndef r(tx):\n    return contains(tx.payee, "payee")\n'
    new = old.replace("Old:Category", "New:Category")
    update_rules_and_apply(old, config)
    update_rules_and_apply(new, config)
    assert [t.category for t in list_transactions(limit=None, neutralize=False)] == ["New:Category"]
    original = capture_state(**SCOPE)

    # Copy the archive; the older rules version gets the newer modification time.
    copy_dir = tmp_path / "copied-vault"
    shutil.copytree(config.path, copy_dir)
    rules = sorted((copy_dir / "rules").glob("*_rules.py"))
    older, newer = rules[-2], rules[-1]
    older.touch()
    assert older.stat().st_mtime_ns > newer.stat().st_mtime_ns

    copied = VaultConfig(copy_dir)
    (fresh_runtime.data_dir / "penny.db").unlink(missing_ok=True)
    bootstrap_application_state(copied)

    assert [t.category for t in list_transactions(limit=None, neutralize=False)] == ["New:Category"]
    assert_states_equal(
        original, capture_state(**SCOPE), ignore_sections=frozenset({"import_hashes"})
    )
