"""Deterministic projection scenarios from the deterministic-projection spec (penny-l3x)."""

from __future__ import annotations

import os
import shutil
from datetime import date

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from penny.cli import main
from penny.server import app
from penny.transactions import list_transactions
from penny.vault import (
    MissingRulesSnapshotError,
    VaultConfig,
    bootstrap_application_state,
    ensure_rules_snapshot,
    latest_rules_path,
    replay_vault,
)
from penny.vault.account_refs import AccountReferenceError
from penny.vault.history import set_entry_enabled
from penny.vault.ledger import Ledger, LedgerEntry
from penny.vault.rules import update_rules_and_apply
from tests.snapshot import assert_states_equal, capture_state
from tests.vault_builders import comdirect_filename, comdirect_statement

SCOPE = {
    "from_date": date(2026, 1, 1),
    "to_date": date(2026, 12, 31),
    "balance_date": date(2026, 4, 1),
}
CAMT = "20260401-12345678-umsatz-camt52v8.CSV"


@pytest.fixture
def two_account_vault(fresh_runtime, fixture_dir) -> VaultConfig:
    config = VaultConfig(fresh_runtime.vault_dir)
    config.initialize()
    client = TestClient(app)
    for name, content in (
        (
            comdirect_filename("20260101-0001"),
            comdirect_statement([("05.01.2026", "Payee X", "-1,00")]),
        ),
        (CAMT, (fixture_dir / CAMT).read_bytes()),
    ):
        assert client.post("/api/import", files={"file": (name, content)}).status_code == 200
    return config


def append_mutation(config: VaultConfig, mutation_type: str, entity_id, payload=None) -> int:
    ledger = Ledger(config.path)
    seq = ledger.next_sequence()
    ledger.append_entry(
        LedgerEntry(
            sequence=seq,
            entry_type="mutation",
            enabled=True,
            timestamp="2026-04-02T00:00:00Z",
            record={
                "mutation_type": mutation_type,
                "entity_type": "account",
                "entity_id": str(entity_id),
                "payload": payload or {},
            },
        )
    )
    return seq


def test_legacy_numeric_reference_resolves_from_creation_order_with_disabled_source(
    two_account_vault,
):
    """A legacy rename written as 'account 2' still reaches the second-created account."""
    config = two_account_vault
    append_mutation(config, "account_updated", 2, {"display_name": "Legacy Name"})
    Ledger(config.path).update_enabled(1, False)  # the earlier source is disabled

    replay_vault(config)

    state = capture_state(**SCOPE)
    assert state["accounts"]["sparkasse:12345678"]["display_name"] == "Legacy Name"
    assert "comdirect:1000000009" not in state["accounts"]  # dormant, not renumbered

    Ledger(config.path).update_enabled(1, True)
    replay_vault(config)
    state = capture_state(**SCOPE)
    assert state["accounts"]["sparkasse:12345678"]["display_name"] == "Legacy Name"
    assert state["accounts"]["comdirect:1000000009"]["display_name"] is None


def test_dormant_mutation_does_not_transfer_to_remaining_account(two_account_vault):
    config = two_account_vault
    append_mutation(config, "account_updated", 1, {"display_name": "Belongs To First"})
    Ledger(config.path).update_enabled(1, False)

    replay_vault(config)
    names = {k: v["display_name"] for k, v in capture_state(**SCOPE)["accounts"].items()}
    assert names == {"sparkasse:12345678": None}

    Ledger(config.path).update_enabled(1, True)
    replay_vault(config)
    names = {k: v["display_name"] for k, v in capture_state(**SCOPE)["accounts"].items()}
    assert names["comdirect:1000000009"] == "Belongs To First"


def test_ambiguous_reference_reports_sequence_and_keeps_last_good_projection(two_account_vault):
    config = two_account_vault
    good = capture_state(**SCOPE)
    seq = append_mutation(config, "account_updated", 99, {"display_name": "Nobody"})

    with pytest.raises(AccountReferenceError) as caught:
        replay_vault(config)

    assert caught.value.sequence == seq
    assert str(seq) in str(caught.value)
    assert_states_equal(good, capture_state(**SCOPE), ignore_sections=frozenset({"import_hashes"}))
    assert list_transactions(limit=None, neutralize=False)  # projection still populated


def test_balance_evidence_disagreeing_with_reference_is_rejected(two_account_vault):
    config = two_account_vault
    ledger = Ledger(config.path)
    seq = ledger.next_sequence()
    ledger.append_entry(
        LedgerEntry(
            sequence=seq,
            entry_type="balance",
            enabled=True,
            timestamp="2026-04-02T00:00:00Z",
            record={
                "filename": "legacy",
                "snapshots": [
                    {
                        "account_id": 1,
                        "account_key": "sparkasse/12345678",  # belongs to account 2
                        "snapshot_date": "2026-04-02",
                        "balance_cents": 100,
                        "note": "",
                    }
                ],
            },
        )
    )
    with pytest.raises(AccountReferenceError) as caught:
        replay_vault(config)
    assert caught.value.sequence == seq


def test_toggle_endpoint_reports_ambiguous_history_without_changing_state(two_account_vault):
    config = two_account_vault
    seq = append_mutation(config, "account_updated", 99, {"display_name": "Nobody"})
    client = TestClient(app)

    response = client.post("/api/imports/1/toggle")

    assert response.status_code == 409
    assert str(seq) in response.json()["detail"]
    assert Ledger(config.path).get_entry(1).enabled is True  # flag restored


def test_cli_rebuild_restores_duplicate_detection(two_account_vault, fixture_dir):
    result = CliRunner().invoke(main, ["db", "rebuild"])
    assert result.exit_code == 0, result.output

    client = TestClient(app)
    again = client.post(
        "/api/import",
        files={
            "file": (
                comdirect_filename("20260101-0001"),
                comdirect_statement([("05.01.2026", "Payee X", "-1,00")]),
            )
        },
    )
    assert again.status_code == 409
    assert "entry #1" in again.json()["detail"]


def test_startup_bootstrap_restores_duplicate_detection(two_account_vault, fixture_dir):
    bootstrap_application_state(two_account_vault)
    client = TestClient(app)
    again = client.post("/api/import", files={"file": (CAMT, (fixture_dir / CAMT).read_bytes())})
    assert again.status_code == 409


# --- rules ----------------------------------------------------------------------------------


def test_default_rules_available_without_recorded_update(fresh_runtime):
    config = VaultConfig(fresh_runtime.vault_dir)
    initial = ensure_rules_snapshot(config)
    assert latest_rules_path(config) == initial
    assert initial.name.startswith("0000_")


def test_unreferenced_newer_file_does_not_replace_recorded_rules(fresh_runtime):
    config = VaultConfig(fresh_runtime.vault_dir)
    ensure_rules_snapshot(config)
    recorded = update_rules_and_apply("from penny.classify import rule\n", config)
    stray = config.rules_dir / "9999_2099-01-01T00:00:00Z_rules.py"
    stray.write_text("raise RuntimeError('must never load')\n")
    os.utime(stray, None)

    assert str(latest_rules_path(config)) == recorded


@pytest.mark.parametrize("missing_directory", [False, True])
def test_missing_active_snapshot_is_an_error_not_a_silent_default(fresh_runtime, missing_directory):
    config = VaultConfig(fresh_runtime.vault_dir)
    ensure_rules_snapshot(config)
    recorded = update_rules_and_apply("from penny.classify import rule\n", config)
    if missing_directory:
        config.rules_dir.rename(config.path / "moved-rules")
    else:
        os.remove(recorded)

    with pytest.raises(MissingRulesSnapshotError, match="missing"):
        latest_rules_path(config)
    with pytest.raises(MissingRulesSnapshotError):
        ensure_rules_snapshot(config)


def test_failed_toggle_keeps_ledger_and_live_projection(two_account_vault):
    config = two_account_vault
    recorded = update_rules_and_apply("from penny.classify import rule\n", config)
    before = capture_state(**SCOPE)
    ledger = config.ledger_path.read_bytes()
    os.remove(recorded)

    with pytest.raises(MissingRulesSnapshotError):
        set_entry_enabled(1, False, config)

    assert config.ledger_path.read_bytes() == ledger
    assert_states_equal(before, capture_state(**SCOPE))
    assert not list(config.path.glob(".penny-replay-*"))


def test_failed_projection_replacement_preserves_previous_state(two_account_vault, monkeypatch):
    config = two_account_vault
    before = capture_state(**SCOPE)
    original_replace = os.replace

    def fail_publication(src, dst, **kwargs):
        if dst == config.db_path:
            raise PermissionError("cannot publish projection")
        return original_replace(src, dst, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_publication)
        with pytest.raises(PermissionError, match="cannot publish"):
            set_entry_enabled(1, False, config)

    assert Ledger(config.path).get_entry(1).enabled
    assert_states_equal(before, capture_state(**SCOPE))
    assert not list(config.path.glob(".penny-replay-*"))
    assert set_entry_enabled(1, False, config) is False
    assert len(list_transactions(limit=None, neutralize=False)) == len(before["transactions"]) - 1


def test_copied_vault_startup_and_explicit_rebuild_agree(fresh_runtime, tmp_path):
    config = VaultConfig(fresh_runtime.vault_dir)
    config.initialize()
    client = TestClient(app)
    client.post(
        "/api/import",
        files={
            "file": (
                comdirect_filename("20260101-0001"),
                comdirect_statement([("05.01.2026", "Payee X", "-1,00")]),
            )
        },
    )
    rules = 'from penny.classify import contains, rule\n\n@rule("{}")\ndef r(tx):\n    return contains(tx.payee, "payee")\n'
    update_rules_and_apply(rules.format("Old:Category"), config)
    update_rules_and_apply(rules.format("New:Category"), config)

    copy_dir = tmp_path / "copy"
    shutil.copytree(config.path, copy_dir)
    for path in (copy_dir / "rules").glob("*_rules.py"):
        os.utime(path, (1, 1))  # destroy timestamp ordering entirely
    copied = VaultConfig(copy_dir)

    bootstrap_application_state(copied)
    via_startup = [t.category for t in list_transactions(limit=None, neutralize=False)]
    replay_vault(copied)
    via_rebuild = [t.category for t in list_transactions(limit=None, neutralize=False)]

    assert via_startup == via_rebuild == ["New:Category"]
