"""Compare incremental vault histories with golden rows and a separate replay."""

import json
import os
import shutil
from contextlib import ExitStack, contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from fastapi.testclient import TestClient
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from penny import db
from penny.accounts import list_accounts
from penny.server import app
from penny.vault import VaultConfig
from penny.vault.ledger import Ledger
from penny.vault.replay import replay_vault
from tests.snapshot import assert_states_equal, capture_state

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "golden"
EXPECTED = json.loads((GOLDEN / "expected.json").read_text())
KEYS = {k: v.replace("/", ":") for k, v in EXPECTED["accounts"].items()}
# Row ranges in the four original exports overlap at a06/a07 and b04.
SOURCES = {
    "umsaetze_1000000001_20260131-1200.csv": ("A", 1, 7),
    "umsaetze_1000000001_20260215-1200.csv": ("A", 6, 12),
    "20260131-20000002-umsatz-camt52v8.CSV": ("B", 1, 4),
    "20260228-20000002-umsatz-camt52v8.CSV": ("B", 4, 7),
}
SCOPE = dict(from_date=date(2026, 1, 1), to_date=date(2026, 2, 28), balance_date=date(2026, 3, 1))


@contextmanager
def isolated_runtime(root, archive=None):
    with TemporaryDirectory(dir=root) as directory, pytest.MonkeyPatch.context() as patch:
        path = Path(directory)
        patch.setenv("PENNY_DATA_DIR", str(path / "data"))
        patch.setenv("PENNY_VAULT_DIR", str(path / "vault"))
        patch.setattr("penny.vault.rules_store._current_rules_path", lambda: path / "rules.py")
        patch.setattr(db, "_instance", None)
        config = VaultConfig()
        if archive:
            shutil.copytree(archive, config.path, ignore=shutil.ignore_patterns("penny.sqlite*"))
        else:
            config.initialize()
        database = db.init_default_db()
        try:
            yield config
        finally:
            database.close()


class VaultHistory(RuleBasedStateMachine):
    def __init__(self, root):
        super().__init__()
        self.root = root
        self.stack = ExitStack()
        self.config = self.stack.enter_context(isolated_runtime(root))
        self.client = TestClient(app)
        self.stack.callback(self.client.close)
        self.ledger = Ledger(self.config.path)
        self.sources = {}
        self.enabled = set()
        self.hidden = set()
        self.names = {}
        self.balances = {}
        self.category = None

    def teardown(self):
        self.stack.close()

    @property
    def active(self):
        return {SOURCES[name][0] for name in self.enabled}

    def account(self, data):
        key = data.draw(st.sampled_from(sorted(self.active - self.hidden)))
        bank = KEYS[key].split(":")[0]
        account = next(a for a in list_accounts() if a.bank == bank)
        return key, f"/api/accounts/{account.id}"

    def upload(self, name, status=200):
        response = self.client.post(
            "/api/import", files={"file": (name, (GOLDEN / name).read_bytes())}
        )
        assert response.status_code == status, response.text

    @initialize(first=st.sampled_from(tuple(SOURCES)))
    def start(self, first):
        self.add(first)

    def add(self, name):
        self.upload(name)
        self.sources[name] = self.ledger.read_entries()[-1].sequence
        self.enabled.add(name)

    @precondition(lambda self: len(self.sources) < len(SOURCES))
    @rule(data=st.data())
    def ingest(self, data):
        self.add(data.draw(st.sampled_from(sorted(SOURCES.keys() - self.sources.keys()))))

    @precondition(lambda self: bool(self.enabled))
    @rule(data=st.data())
    def duplicate(self, data):
        before = self.config.ledger_path.read_bytes()
        self.upload(data.draw(st.sampled_from(sorted(self.enabled))), 409)
        assert self.config.ledger_path.read_bytes() == before

    @rule(data=st.data())
    def toggle(self, data):
        name = data.draw(st.sampled_from(sorted(self.sources)))
        response = self.client.post(f"/api/imports/{self.sources[name]}/toggle")
        self.enabled.symmetric_difference_update({name})
        assert response.json()["enabled"] == (name in self.enabled)

    @precondition(lambda self: bool(self.active - self.hidden))
    @rule(data=st.data(), name=st.sampled_from(["Cash", "Savings"]))
    def rename(self, data, name):
        key, url = self.account(data)
        assert self.client.patch(url, params={"display_name": name}).is_success
        self.names[key] = name

    @precondition(lambda self: bool(self.active - self.hidden))
    @rule(data=st.data())
    def hide(self, data):
        key, url = self.account(data)
        assert self.client.delete(url).is_success
        self.hidden.add(key)

    @precondition(lambda self: bool(self.active - self.hidden))
    @rule(data=st.data(), cents=st.integers(-100000, 100000))
    def balance(self, data, cents):
        key, url = self.account(data)
        body = {"balance_date": "2026-03-01", "balance_cents": cents}
        assert self.client.post(f"{url}/balance", json=body).is_success
        self.balances[key] = cents

    @rule(category=st.sampled_from(["Review", "Other"]))
    def classify(self, category):
        content = (
            f'from penny.classify import rule\n@rule("{category}")\ndef all_rows(tx): return True\n'
        )
        response = self.client.post("/api/import", files={"file": ("rules.py", content)})
        assert response.is_success, response.text
        self.category = category

    @rule()
    def rebuild(self):
        assert self.client.post("/api/rebuild").is_success

    @invariant()
    def check_projection(self):
        live = capture_state(**SCOPE)
        assert sorted(a.bank for a in list_accounts()) == sorted(
            KEYS[k].split(":")[0] for k in self.active - self.hidden
        )
        assert set(live["accounts"]) == {KEYS[k] for k in self.active}
        for k in self.active:
            account = live["accounts"][KEYS[k]]
            assert account["hidden"] == (k in self.hidden)
            if k in self.names:
                assert account["display_name"] == self.names[k]
        assert {k: a["balance_cents"] for k, a in live["anchors"].items()} == {
            f"{KEYS[k]}@2026-03-01": self.balances[k] for k in self.active & self.balances.keys()
        }
        assert sorted(h["sequence"] for h in live["import_hashes"].values()) == sorted(
            self.sources[name] for name in self.enabled
        )
        rows = set()
        for name in self.enabled:
            key, start, stop = SOURCES[name]
            rows.update(f"{key.lower()}{i:02}" for i in range(start, stop + 1))
        expected = sorted(
            (KEYS[k], day, cents) for row, k, day, cents, _ in EXPECTED["rows"] if row in rows
        )
        actual = live["transactions"].values()
        assert sorted((tx["account"], tx["date"], tx["amount_cents"]) for tx in actual) == expected
        if self.category:
            assert all(tx["category"] == self.category for tx in actual)
        with isolated_runtime(self.root, self.config.path) as copy:
            replay_vault(copy)
            assert_states_equal(live, capture_state(**SCOPE))


def test_vault_histories(fresh_runtime):
    extended = os.getenv("PENNY_EXTENDED_HISTORIES") == "1"
    run_state_machine_as_test(
        lambda: VaultHistory(fresh_runtime.root_dir),
        settings=settings(
            max_examples=100 if extended else 12,
            stateful_step_count=30 if extended else 8,
            deadline=None,
        ),
    )
