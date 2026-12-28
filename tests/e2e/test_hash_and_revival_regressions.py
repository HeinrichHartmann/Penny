"""P0 review follow-ups for penny-l3x.

1. Batch ingests deduplicate by the combined bytes of their files; the same hash
   semantics must hold live and after a rebuild.
2. Rename and snapshot mutations on an account must survive disabling one of its
   sources while another enabled source remains, including when a later import
   revives an account that was absent.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from penny.accounts import list_accounts
from penny.server import app
from penny.vault import VaultConfig, ingest_csv_files, replay_vault
from penny.vault.ingest import DuplicateImportError
from penny.vault.ledger import Ledger
from tests.snapshot import assert_states_equal, capture_state
from tests.vault_builders import comdirect_filename, comdirect_statement

SCOPE = {
    "from_date": date(2026, 1, 1),
    "to_date": date(2026, 12, 31),
    "balance_date": date(2026, 4, 1),
}
ACCOUNT = "comdirect:1000000009"

JAN = [("05.01.2026", "Payee Jan", "-11,00")]
FEB = [("05.02.2026", "Payee Feb", "-22,00")]
MAR = [("05.03.2026", "Payee Mar", "-33,00")]


@pytest.fixture
def config(fresh_runtime) -> VaultConfig:
    cfg = VaultConfig(fresh_runtime.vault_dir)
    cfg.initialize()
    return cfg


@pytest.fixture
def client(config) -> TestClient:
    return TestClient(app)


def upload(client: TestClient, stamp: str, rows, expect: int = 200):
    response = client.post(
        "/api/import",
        files={"file": (comdirect_filename(stamp), comdirect_statement(rows))},
    )
    assert response.status_code == expect, response.text


def batch() -> list[tuple[str, bytes]]:
    return [
        (comdirect_filename("20260101-0001"), comdirect_statement(JAN)),
        (comdirect_filename("20260201-0001"), comdirect_statement(FEB)),
    ]


# --- 1. batch hash semantics ----------------------------------------------------------------


def test_batch_retry_is_detected_after_rebuild(config):
    ingest_csv_files(batch(), config)
    with pytest.raises(DuplicateImportError) as live:
        ingest_csv_files(batch(), config)
    assert live.value.existing_sequence == 1

    replay_vault(config)

    with pytest.raises(DuplicateImportError) as rebuilt:
        ingest_csv_files(batch(), config)
    assert rebuilt.value.existing_sequence == 1
    with pytest.raises(DuplicateImportError):  # file order must not matter
        ingest_csv_files(list(reversed(batch())), config)
    assert len(Ledger(config.path).read_entries()) == 1


def test_duplicate_index_is_identical_live_and_rebuilt(config, client):
    ingest_csv_files(batch(), config)  # batch entry
    upload(client, "20260301-0001", MAR)  # single-file entry
    live = capture_state(**SCOPE)
    assert len(live["import_hashes"]) == 2  # one hash per entry

    replay_vault(config)

    assert_states_equal(live, capture_state(**SCOPE))  # import_hashes included


# --- 2. mutations survive while another source remains --------------------------------------


def test_zero_balance_without_note_survives_replay(client, config):
    upload(client, "20260101-0001", JAN)
    account = list_accounts()[0]
    response = client.post(
        f"/api/accounts/{account.id}/balance",
        json={"balance_cents": 0, "balance_date": "2026-03-01"},
    )
    assert response.is_success
    live = capture_state(**SCOPE)
    assert live["anchors"][f"{ACCOUNT}@2026-03-01"]["balance_cents"] == 0
    replay_vault(config)
    assert_states_equal(live, capture_state(**SCOPE))


@pytest.mark.parametrize("legacy", [False, True])
def test_later_statement_preserves_archive_identity_policy(client, config, legacy, monkeypatch):
    upload(client, "20260101-0001", JAN)
    account = list_accounts()[0]
    assert client.delete(f"/api/accounts/{account.id}").is_success
    if legacy:
        append = Ledger.append_entry

        def append_legacy(ledger, entry):
            entry.record.pop("include_hidden_accounts", None)
            append(ledger, entry)

        monkeypatch.setattr(Ledger, "append_entry", append_legacy)
    upload(client, "20260201-0001", FEB)
    live = capture_state(**SCOPE)
    expected = [(account.id, True)]
    if legacy:
        expected.append((account.id + 1, False))
    assert sorted((a.id, a.hidden) for a in list_accounts(include_hidden=True)) == expected
    assert live["totals"]["raw"]["count"] == 2
    replay_vault(config)
    assert sorted((a.id, a.hidden) for a in list_accounts(include_hidden=True)) == expected
    assert_states_equal(live, capture_state(**SCOPE))


def _jan_rename_snapshot_feb(client: TestClient) -> int:
    upload(client, "20260101-0001", JAN)
    account_id = list_accounts(include_hidden=True)[0].id
    client.patch(f"/api/accounts/{account_id}", params={"display_name": "Renamed"})
    snap = client.post(
        f"/api/accounts/{account_id}/balance",
        json={"balance_cents": 123456, "balance_date": "2026-02-01"},
    )
    assert snap.status_code == 200, snap.text
    upload(client, "20260201-0001", FEB)
    return account_id


def test_disabling_january_keeps_rename_and_snapshot_while_february_remains(client, config):
    _jan_rename_snapshot_feb(client)

    assert client.post("/api/imports/1/toggle").json()["enabled"] is False

    state = capture_state(**SCOPE)
    assert state["accounts"][ACCOUNT]["display_name"] == "Renamed"
    assert state["anchors"][f"{ACCOUNT}@2026-02-01"]["balance_cents"] == 123456
    assert sorted(t["payee"] for t in state["transactions"].values()) == ["Payee Feb"]

    client.post("/api/imports/1/toggle")  # re-enable
    state = capture_state(**SCOPE)
    assert state["accounts"][ACCOUNT]["display_name"] == "Renamed"
    assert f"{ACCOUNT}@2026-02-01" in state["anchors"]


def test_new_import_revives_absent_account_with_its_earlier_mutations(client, config):
    upload(client, "20260101-0001", JAN)
    account_id = list_accounts(include_hidden=True)[0].id
    client.patch(f"/api/accounts/{account_id}", params={"display_name": "Renamed"})
    client.post(
        f"/api/accounts/{account_id}/balance",
        json={"balance_cents": 123456, "balance_date": "2026-02-01"},
    )

    client.post("/api/imports/1/toggle")  # January is the only source: account goes absent
    assert capture_state(**SCOPE)["accounts"] == {}

    upload(client, "20260201-0001", FEB)  # revives it live

    live = capture_state(**SCOPE)
    assert live["accounts"][ACCOUNT]["display_name"] == "Renamed"
    assert live["anchors"][f"{ACCOUNT}@2026-02-01"]["balance_cents"] == 123456

    replay_vault(config)
    assert_states_equal(live, capture_state(**SCOPE))
