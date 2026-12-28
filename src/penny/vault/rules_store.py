"""Versioned storage for Python classification rules."""

from __future__ import annotations

import importlib.resources
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from penny.vault.config import VaultConfig


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _current_rules_path() -> Path:
    return Path.home() / "Penny" / "rules.py"


def _write_current_rules_copy(content: str) -> Path:
    """Atomically refresh the flattened current rules.py mirror."""
    path = _current_rules_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=".rules.py.tmp.", text=True)
    try:
        with open(tmp_fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        Path(tmp_path).replace(path)
    except Exception:
        Path(tmp_path).unlink(missing_ok=True)
        raise

    return path


def default_rules_template() -> str:
    return (
        importlib.resources.files("penny").joinpath("default_rules.py").read_text(encoding="utf-8")
    )


class MissingRulesSnapshotError(FileNotFoundError):
    """The ledger records an active rules snapshot whose file is not in the vault."""


def latest_rules_path(config: VaultConfig | None = None) -> Path | None:
    """Return the active rules snapshot.

    The active snapshot is the enabled `rules` ledger entry with the highest
    sequence, independent of file timestamps and of unreferenced files. Only a vault
    with no recorded rules update falls back to its initial default snapshot. A
    recorded snapshot that is missing is an error, never silently replaced.
    """
    from penny.vault.ledger import Ledger

    cfg = config or VaultConfig()
    recorded = [
        entry
        for entry in Ledger(cfg.path).read_entries()
        if entry.entry_type == "rules" and entry.enabled
    ]
    if recorded:
        active = max(recorded, key=lambda entry: entry.sequence)
        path = cfg.rules_dir / active.record["filename"]
        if not path.is_file():
            raise MissingRulesSnapshotError(
                f"Rules snapshot {active.record['filename']} (ledger entry {active.sequence}) "
                f"is missing from {cfg.rules_dir}"
            )
        return path

    initial = sorted(cfg.rules_dir.glob("0000_*_rules.py"))
    return initial[-1] if initial else None


def ensure_rules_snapshot(config: VaultConfig | None = None) -> Path:
    cfg = config or VaultConfig()
    if not cfg.is_initialized():
        cfg.initialize()

    existing = latest_rules_path(cfg)
    if existing is not None:
        return existing

    path = cfg.rules_dir / f"0000_{_timestamp()}_rules.py"
    path.write_text(default_rules_template(), encoding="utf-8")
    return path


def save_rules_snapshot(content: str, config: VaultConfig | None = None) -> Path:
    """Save a rules snapshot to the rules/ directory and record in ledger."""
    from penny.vault.ledger import Ledger, LedgerEntry

    cfg = config or VaultConfig()
    if not cfg.is_initialized():
        cfg.initialize()

    ledger = Ledger(cfg.path)
    sequence = ledger.next_sequence()
    timestamp = _timestamp()

    filename = f"{sequence:04d}_{timestamp}_rules.py"
    path = cfg.rules_dir / filename
    path.write_text(content, encoding="utf-8")

    # Record in ledger
    entry = LedgerEntry(
        sequence=sequence,
        entry_type="rules",
        enabled=True,
        timestamp=timestamp,
        record={"filename": filename},
    )
    ledger.append_entry(entry)
    _write_current_rules_copy(content)

    return path
