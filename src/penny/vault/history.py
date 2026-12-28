"""History edits: enabling and disabling ledger entries."""

from __future__ import annotations

from penny.vault.config import VaultConfig
from penny.vault.ledger import Ledger
from penny.vault.replay import replay_vault

TOGGLEABLE_ENTRY_TYPES = frozenset({"ingest", "balance"})


class EntryNotFoundError(LookupError):
    """No ledger entry has the requested sequence."""


class EntryNotToggleableError(ValueError):
    """The entry type cannot be enabled or disabled."""


def set_entry_enabled(
    sequence: int,
    enabled: bool | None = None,
    config: VaultConfig | None = None,
) -> bool:
    """Enable, disable or (when `enabled` is None) toggle a ledger entry.

    The projection is rebuilt from the enabled entries rather than patched, so
    overlapping exports, account references, duplicate detection and
    classifications always match a clean replay. If the rebuild fails, the flag
    is restored; ambiguous histories are rejected before the projection is touched.

    Returns the new enabled state.
    """
    cfg = config or VaultConfig()
    ledger = Ledger(cfg.path)
    entry = ledger.get_entry(sequence)
    if entry is None:
        raise EntryNotFoundError(f"Import entry {sequence} not found")
    if entry.entry_type not in TOGGLEABLE_ENTRY_TYPES:
        raise EntryNotToggleableError("Only ingest and balance entries can be toggled")

    previous = entry.enabled
    new_state = (not previous) if enabled is None else enabled
    if new_state == previous:
        return new_state

    ledger.update_enabled(sequence, new_state)
    try:
        replay_vault(cfg)
    except Exception:
        ledger.update_enabled(sequence, previous)
        raise
    return new_state
