"""Helpers for running the persisted rules snapshot against stored transactions."""

from __future__ import annotations

from penny.classify.engine import load_rules_config
from penny.classify.pipeline import PipelineResult, run_full_classification
from penny.transactions import list_transactions


def run_stored_rules(
    *,
    config=None,
    ensure_rules: bool = False,
    include_hidden: bool = True,
) -> PipelineResult | None:
    """Run the latest persisted rules snapshot against stored transactions.

    Classifies and links transfers, exactly like `penny apply`, so a rebuilt or
    freshly imported projection reports the same neutralized totals as the live one.
    """
    from penny.vault.config import VaultConfig
    from penny.vault.rules_store import ensure_rules_snapshot, latest_rules_path

    cfg = config or VaultConfig()
    rules_path = ensure_rules_snapshot(cfg) if ensure_rules else latest_rules_path(cfg)
    if rules_path is None or not rules_path.exists():
        return None

    transactions = list_transactions(limit=None, neutralize=False, include_hidden=include_hidden)
    if not transactions:
        return None

    return run_full_classification(transactions, load_rules_config(rules_path), persist=True)
