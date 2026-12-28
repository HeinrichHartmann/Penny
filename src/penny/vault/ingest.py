"""Ingest service - write CSV imports to vault and apply."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from penny.db import connect
from penny.sql import check_import_hash_sql
from penny.vault.apply import IngestResult, apply_ingest, compute_entry_hash
from penny.vault.config import VaultConfig
from penny.vault.ledger import Ledger, LedgerEntry

if TYPE_CHECKING:
    pass


# App version - should come from package metadata
APP_VERSION = "0.2.0"


class DuplicateImportError(Exception):
    """Raised when attempting to import a CSV that has already been imported."""

    def __init__(self, content_hash: str, existing_sequence: int):
        self.content_hash = content_hash
        self.existing_sequence = existing_sequence
        super().__init__(f"Duplicate CSV: content already imported in entry #{existing_sequence}")


def _compute_content_hash(content: bytes) -> str:
    """Compute SHA256 hash of content."""
    return hashlib.sha256(content).hexdigest()


def _check_duplicate_import(content_hash: str) -> int | None:
    """Check if content hash already exists. Returns existing sequence or None."""
    conn = connect()
    try:
        row = conn.execute(check_import_hash_sql(), (content_hash,)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


class InvalidStatementError(ValueError):
    """The statement cannot be parsed. Nothing was published."""


class CommittedImportError(RuntimeError):
    """An import was published to the ledger but a later step failed.

    The entry is safe: retrying the same upload finishes it by sequence, and a
    restart (replay) applies it. Nothing is appended a second time.
    """

    def __init__(self, sequence: int, step: str, cause: Exception):
        self.sequence = sequence
        self.step = step
        self.cause = cause
        super().__init__(f"Import committed as entry #{sequence}, but {step} failed: {cause}")


def _validate_statement(parser, source) -> None:
    """Parse before publishing, so an unusable file never becomes a ledger entry."""
    try:
        detection = parser.detect(source)
        if not detection.bank_account_number:
            raise ValueError("no bank account number detected")
        parser.parse(source, account_id=0)
        parser.extract_balances(source)
    except Exception as exc:
        raise InvalidStatementError(f"Cannot parse {source.filename}: {exc}") from exc


def _find_committed_entry(ledger: Ledger, content_hash: str) -> LedgerEntry | None:
    """An enabled entry published with this content that is missing from the projection."""
    for entry in ledger.read_entries():
        if (
            entry.entry_type == "ingest"
            and entry.enabled
            and entry.record.get("content_hash") == content_hash
        ):
            return entry
    return None


def _apply_committed(entry: LedgerEntry, config: VaultConfig) -> IngestResult:
    try:
        result = apply_ingest(entry, config)
    except Exception as exc:
        raise CommittedImportError(entry.sequence, "projection", exc) from exc
    result.sequence = entry.sequence
    return result


def _publish(
    config: VaultConfig,
    ledger: Ledger,
    parser,
    files: dict[str, bytes],
    content_hash: str,
) -> IngestResult:
    """Archive the files, append the ledger entry and apply it.

    Failures before the ledger append leave nothing behind. A retry of content that
    is already published but not in the duplicate index (the apply failed) finishes
    that entry instead of appending another.
    """
    existing = _find_committed_entry(ledger, content_hash)
    if existing is not None:
        return _apply_committed(existing, config)

    sequence = ledger.next_sequence()
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    tx_dir = config.path / "transactions"
    tx_dir.mkdir(parents=True, exist_ok=True)

    entry = LedgerEntry(
        sequence=sequence,
        entry_type="ingest",
        enabled=True,
        timestamp=timestamp,
        record={
            "csv_files": list(files),
            "parser": parser.bank,
            "parser_version": f"{parser.bank}@1",
            "app_version": APP_VERSION,
            "content_hash": content_hash,
            "include_hidden_accounts": True,
        },
    )

    written = []
    try:
        for filename, content in files.items():
            path = tx_dir / f"PI{sequence:04d}_{filename}"
            path.write_bytes(content)
            written.append(path)
        ledger.append_entry(entry)
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise

    return _apply_committed(entry, config)


@dataclass
class IngestRequest:
    """Request to ingest CSV file(s)."""

    filename: str
    content: str | bytes
    csv_type: str | None = None


def ingest_csv(
    request: IngestRequest,
    config: VaultConfig | None = None,
) -> IngestResult:
    """Ingest a CSV file through the vault.

    Flow:
    1. Detect parser from filename/content
    2. Write files to transactions/{seq}_{timestamp}/
    3. Write manifest.json
    4. Append to history.tsv
    5. Apply entry (parse, store transactions)

    Args:
        request: The ingest request with filename and content
        config: Optional vault config

    Returns:
        IngestResult with account and transaction details
    """
    from penny.ingest import CsvSource, DetectionError, match_source

    if config is None:
        config = VaultConfig()

    # Ensure vault is initialized
    if not config.is_initialized():
        config.initialize()

    ledger = Ledger(config.path)

    source = CsvSource.from_content(request.filename, request.content)

    # Check for duplicate import
    content_hash = _compute_content_hash(source.raw_bytes)
    existing_sequence = _check_duplicate_import(content_hash)
    if existing_sequence is not None:
        raise DuplicateImportError(content_hash, existing_sequence)

    # Detect parser first (fail fast if unknown format)
    try:
        parser = match_source(source, csv_type=request.csv_type)
    except DetectionError:
        raise

    _validate_statement(parser, source)
    return _publish(config, ledger, parser, {source.filename: source.raw_bytes}, content_hash)


def ingest_csv_files(
    files: list[tuple[str, str | bytes]],
    config: VaultConfig | None = None,
) -> IngestResult:
    """Ingest multiple CSV files as a single entry.

    Args:
        files: List of (filename, content) tuples
        config: Optional vault config

    Returns:
        IngestResult with combined account and transaction details
    """
    from penny.ingest import CsvSource, match_source

    if not files:
        raise ValueError("No files to ingest")

    if config is None:
        config = VaultConfig()

    # Ensure vault is initialized
    if not config.is_initialized():
        config.initialize()

    ledger = Ledger(config.path)

    # Process all files - they should all be for the same parser/account
    content_dict: dict[str, bytes] = {}
    parser = None
    filenames = []

    for filename, content in files:
        source = CsvSource.from_content(filename, content)

        # Detect parser (all files should match same parser)
        file_parser = match_source(source)
        if parser is None:
            parser = file_parser
        elif parser.bank != file_parser.bank:
            raise ValueError(f"Mixed file formats: {parser.bank} vs {file_parser.bank}")

        content_dict[source.filename] = source.raw_bytes
        filenames.append(source.filename)

    if parser is None:
        raise ValueError("No files to ingest")

    # Check for duplicate import (combined hash of all files)
    content_hash = compute_entry_hash(content_dict)
    existing_sequence = _check_duplicate_import(content_hash)
    if existing_sequence is not None:
        raise DuplicateImportError(content_hash, existing_sequence)

    for filename, content in files:
        _validate_statement(parser, CsvSource.from_content(filename, content))
    return _publish(config, ledger, parser, content_dict, content_hash)
