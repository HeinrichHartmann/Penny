"""Sparkasse bank module."""

from __future__ import annotations

import re

from penny.ingest.base import BankModule, CsvSource, DetectionResult
from penny.ingest.formats.camt_v8 import CamtV8Parser
from penny.transactions import Transaction


class SparkasseBank(BankModule):
    """Sparkasse bank - uses CAMT V8 CSV format."""

    name = "Sparkasse"
    bank = "sparkasse"
    filename_pattern = re.compile(r"^\d{8}-\d+-umsatz-camt52v8(?:\(\d+\))?\.CSV$", re.IGNORECASE)
    expected_filename_hint = "YYYYMMDD-ACCOUNTNUMBER-umsatz-camt52v8.CSV (or ...camt52v8(1).CSV)"

    def __init__(self) -> None:
        self._parser = CamtV8Parser()

    def content_signature_matches(self, content: str) -> bool:
        """Return True when the file content looks like CAMT V8."""
        return '"Auftragskonto"' in content and '"Buchungstag"' in content

    def match(self, source: CsvSource) -> bool:
        if not self.filename_pattern.match(source.filename):
            return False
        return self.content_signature_matches(source.text)

    def export_date(self, source: CsvSource):
        """{YYYYMMDD}-{account}-umsatz-camt52v8.CSV"""
        from datetime import datetime

        try:
            return datetime.strptime(source.filename[:8], "%Y%m%d").date()
        except ValueError:
            return None

    def detect(self, source: CsvSource) -> DetectionResult:
        match = self.filename_pattern.match(source.filename)
        if match is None:
            raise ValueError(
                f"Filename does not match expected Sparkasse format: {self.expected_filename_hint}"
            )

        # Extract account number from filename: YYYYMMDD-ACCOUNTNUM-umsatz-camt52v8.CSV
        parts = source.filename.split("-")
        account_number = parts[1] if len(parts) >= 2 else None

        # Extract IBAN from content
        iban = self._parser.extract_iban(source.text)

        return DetectionResult(
            parser_name=self.name,
            bank=self.bank,
            bank_account_number=account_number,
            iban=iban,
            detected_subaccounts=["giro"],
            confidence=1.0,
        )

    def parse(self, source: CsvSource, account_id: int) -> list[Transaction]:
        """Parse Sparkasse CAMT V8 transactions."""
        return self._parser.parse(source.text, account_id)
