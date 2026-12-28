"""Recovery from failed or interrupted vault operations (penny-qi6).

Faults are injected at real boundaries (file permissions, corrupted archives, a
failing replacement), never by replacing the persistence layer. Each test uses an
isolated temporary vault and checks the caller-visible outcome, the ledger and the
projection before and after a restart.
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from penny.config import default_db_path
from penny.server import app
from penny.transactions import list_transactions
from penny.vault import (
    VaultConfig,
    latest_rules_path,
    replay_vault,
    save_rules_snapshot,
)
from penny.vault.ledger import Ledger
from penny.vault.rules import update_rules_and_apply
from tests.snapshot import assert_states_equal, capture_state
from tests.vault_builders import comdirect_filename, comdirect_statement

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="permission faults need a non-root user")

SCOPE = {
    "from_date": date(2026, 1, 1),
    "to_date": date(2026, 12, 31),
    "balance_date": date(2026, 4, 1),
}
JAN = [("05.01.2026", "Payee Jan", "-11,00")]
FEB = [("05.02.2026", "Payee Feb", "-22,00")]

RULE_TEMPLATE = (
    "from penny.classify import contains, rule\n\n"
    '@rule("{category}")\ndef r(tx):\n    return contains(tx.payee, "payee")\n'
)


@pytest.fixture
def config(fresh_runtime) -> VaultConfig:
    cfg = VaultConfig(fresh_runtime.vault_dir)
    cfg.initialize()
    return cfg


@pytest.fixture
def client(config) -> TestClient:
    return TestClient(app)


def upload(client, stamp, rows, *, filename=None, content=None):
    return client.post(
        "/api/import",
        files={
            "file": (
                filename or comdirect_filename(stamp),
                content if content is not None else comdirect_statement(rows),
            )
        },
    )


@contextmanager
def read_only(path: Path):
    """Real fault: the path rejects writes until the context ends."""
    mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(0o555 if path.is_dir() else 0o444)
    try:
        yield
    finally:
        path.chmod(mode)


def ingest_entries(config) -> list:
    return [e for e in Ledger(config.path).read_entries() if e.entry_type == "ingest"]


def rules_entries(config) -> list:
    return [e for e in Ledger(config.path).read_entries() if e.entry_type == "rules"]


def archived(config) -> list[str]:
    return sorted(p.name for p in config.transactions_dir.iterdir())


def staging_leftovers() -> list[str]:
    return sorted(
        p.name for p in default_db_path().parent.iterdir() if p.name.startswith(".penny-replay-")
    )


def payees() -> list[str]:
    return sorted(t.payee for t in list_transactions(limit=None, neutralize=False))


def hashes() -> list[str]:
    return sorted(capture_state(**SCOPE)["import_hashes"])


# --- rejection before ledger publication --------------------------------------------------


def test_invalid_candidate_rules_leave_previous_rules_active(client, config):
    update_rules_and_apply(RULE_TEMPLATE.format(category="Old:Category"), config)
    active = latest_rules_path(config)
    entries_before = len(rules_entries(config))
    assert upload(client, "20260101-0001", JAN).status_code == 200

    broken = client.put("/api/rules", json={"content": "def broken(:\n"})

    assert broken.status_code >= 400
    assert len(rules_entries(config)) == entries_before, "invalid rules were published"
    assert latest_rules_path(config) == active
    assert [t.category for t in list_transactions(limit=None, neutralize=False)] == ["Old:Category"]
    # A later import still classifies with the previous working rules.
    assert upload(client, "20260201-0001", FEB).status_code == 200
    assert {t.category for t in list_transactions(limit=None, neutralize=False)} == {"Old:Category"}


def test_invalid_rules_file_import_is_rejected_without_publication(client, config):
    update_rules_and_apply(RULE_TEMPLATE.format(category="Old:Category"), config)
    before = len(rules_entries(config))

    response = client.post(
        "/api/import", files={"file": ("rules.py", b"raise RuntimeError('boom')\n")}
    )

    assert response.status_code >= 400
    assert len(rules_entries(config)) == before


def test_malformed_statement_is_rejected_without_trace(client, config):
    assert upload(client, "20260101-0001", JAN).status_code == 200
    state = capture_state(**SCOPE)
    entries, files, marks = len(ingest_entries(config)), archived(config), hashes()

    bad = upload(client, "20260201-0001", [("05.02.2026", "Payee Feb", "not-an-amount")])

    assert 400 <= bad.status_code < 500
    assert len(ingest_entries(config)) == entries
    assert archived(config) == files
    assert hashes() == marks
    assert_states_equal(state, capture_state(**SCOPE))
    replay_vault(config)  # nothing poisonous survives a restart
    assert_states_equal(state, capture_state(**SCOPE))


def test_staging_write_error_leaves_nothing_behind_and_retry_succeeds_once(client, config):
    state = capture_state(**SCOPE)

    with read_only(config.transactions_dir):
        failed = upload(client, "20260101-0001", JAN)

    assert failed.status_code >= 400
    assert ingest_entries(config) == []
    assert archived(config) == []
    assert hashes() == []
    assert_states_equal(state, capture_state(**SCOPE))

    assert upload(client, "20260101-0001", JAN).status_code == 200
    assert upload(client, "20260101-0001", JAN).status_code == 409
    assert len(ingest_entries(config)) == 1
    assert payees() == ["Payee Jan"]


def test_ledger_write_error_removes_the_staged_archive_file(client, config):
    with read_only(config.ledger_path):
        failed = upload(client, "20260101-0001", JAN)

    assert failed.status_code >= 400
    assert ingest_entries(config) == []
    assert archived(config) == [], "orphan archive file left behind"
    assert hashes() == []
    assert upload(client, "20260101-0001", JAN).status_code == 200
    assert len(ingest_entries(config)) == 1


# --- failure after ledger publication ------------------------------------------------------


def test_classification_failure_identifies_committed_import_and_retries_once(client, config):
    update_rules_and_apply(RULE_TEMPLATE.format(category="Good:Category"), config)
    assert upload(client, "20260101-0001", JAN).status_code == 200
    save_rules_snapshot("def broken(:\n", config)  # the cause: a published, unusable snapshot

    failed = upload(client, "20260201-0001", FEB)

    assert failed.status_code == 500
    committed = ingest_entries(config)[-1].sequence
    assert f"#{committed}" in failed.json()["detail"], "committed sequence not identified"
    assert failed.headers["x-penny-committed-sequence"] == str(committed)
    assert failed.headers["x-penny-failed-step"] == "classification"
    assert payees() == ["Payee Feb", "Payee Jan"], "earlier import must stay intact"

    update_rules_and_apply(RULE_TEMPLATE.format(category="Fixed:Category"), config)
    for _ in range(3):  # repeated retries never append a second copy
        assert upload(client, "20260201-0001", FEB).status_code == 409
    assert len(ingest_entries(config)) == 2

    replay_vault(config)  # restart
    assert payees() == ["Payee Feb", "Payee Jan"]
    assert {t.category for t in list_transactions(limit=None, neutralize=False)} == {
        "Fixed:Category"
    }


def test_projection_failure_after_publication_is_recovered_by_retry_exactly_once(client, config):
    assert upload(client, "20260101-0001", JAN).status_code == 200
    state_before = capture_state(**SCOPE)

    with read_only(default_db_path()):
        failed = upload(client, "20260201-0001", FEB)

    assert failed.status_code == 500
    committed = ingest_entries(config)[-1].sequence
    assert committed == 2
    assert failed.headers["x-penny-committed-sequence"] == str(committed)
    assert failed.headers["x-penny-failed-step"] == "projection"
    assert_states_equal(state_before, capture_state(**SCOPE))  # earlier import intact

    # Retrying recovers the committed entry by sequence instead of appending again ...
    retry = upload(client, "20260201-0001", FEB)
    assert retry.status_code == 200, retry.text
    assert payees() == ["Payee Feb", "Payee Jan"]
    # ... and every further retry is a plain duplicate.
    for _ in range(2):
        assert upload(client, "20260201-0001", FEB).status_code == 409
    assert len(ingest_entries(config)) == 2

    replay_vault(config)
    assert payees() == ["Payee Feb", "Payee Jan"]


# --- recoverable rebuild -------------------------------------------------------------------


@pytest.fixture
def two_imports(client, config):
    assert upload(client, "20260101-0001", JAN).status_code == 200
    assert upload(client, "20260201-0001", FEB).status_code == 200
    return capture_state(**SCOPE)


def corrupt_second_archive(config) -> tuple[Path, bytes]:
    """Break a data row only: the file still identifies its account, so the failure
    happens midway through replay rather than in the up-front reference check."""
    path = config.transactions_dir / f"PI0002_{comdirect_filename('20260201-0001')}"
    original = path.read_bytes()
    assert b"-22,00" in original
    path.write_bytes(original.replace(b"-22,00", b"not-an-amount"))
    return path, original


def test_rebuild_failing_midway_preserves_last_complete_projection(config, two_imports):
    path, original = corrupt_second_archive(config)
    ledger_bytes = config.ledger_path.read_bytes()

    with pytest.raises(Exception):  # noqa: B017 - any failure must be reported
        replay_vault(config)

    # The last complete projection is still there and serves the earlier state.
    assert default_db_path().exists()
    assert_states_equal(two_imports, capture_state(**SCOPE), ignore_sections=frozenset())
    assert config.ledger_path.read_bytes() == ledger_bytes
    assert staging_leftovers() == []

    path.write_bytes(original)  # remove the fault
    replay_vault(config)
    assert_states_equal(two_imports, capture_state(**SCOPE))


def test_failure_replacing_the_staged_database_preserves_previous_projection(
    config, two_imports, monkeypatch
):
    real_replace = Path.replace

    def failing_replace(self, target):
        if self.name.startswith(".penny-replay-"):
            raise OSError("simulated failure replacing the projection")
        return real_replace(self, target)

    # Scope the fault: monkeypatch.undo() would also revert the fixtures that isolate
    # PENNY_VAULT_DIR and send later calls to the real default vault.
    with monkeypatch.context() as scoped, pytest.raises(OSError, match="simulated"):
        scoped.setattr(Path, "replace", failing_replace)
        replay_vault(config)

    assert_states_equal(two_imports, capture_state(**SCOPE))
    assert staging_leftovers() == []

    replay_vault(config)  # clean restart agrees with uninterrupted replay
    assert_states_equal(two_imports, capture_state(**SCOPE))
