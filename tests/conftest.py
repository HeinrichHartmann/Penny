"""Session-wide safety net: tests must never resolve to the user's real Penny data.

Per-test fixtures point PENNY_VAULT_DIR / PENNY_DATA_DIR at their own temporary
directories. If one of those patches is ever reverted early (for example by
`monkeypatch.undo()`), lookups fall back to this throwaway sandbox instead of
`~/Documents/Penny`.

HOME and the XDG base directories are redirected too, so code that falls back
to `Path.home()` (for example the `~/Penny/rules.py` mirror) never writes to the
real home directory.
"""

from __future__ import annotations

import os
import shutil
import tempfile

_SANDBOX: str | None = None


def pytest_configure(config):  # noqa: ARG001
    global _SANDBOX
    _SANDBOX = tempfile.mkdtemp(prefix="penny-test-sandbox-")
    os.environ["PENNY_VAULT_DIR"] = os.path.join(_SANDBOX, "vault")
    os.environ["PENNY_DATA_DIR"] = os.path.join(_SANDBOX, "data")
    os.environ["HOME"] = os.path.join(_SANDBOX, "home")
    for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        os.environ[var] = os.path.join(_SANDBOX, "home", var.lower())


def pytest_unconfigure(config):  # noqa: ARG001
    if _SANDBOX:
        shutil.rmtree(_SANDBOX, ignore_errors=True)
