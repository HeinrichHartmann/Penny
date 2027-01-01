"""Comdirect bank module."""

from __future__ import annotations

import csv
import re
from datetime import datetime, timedelta

from penny.ingest.base import BalanceSnapshot, BankModule, CsvSource, DetectionResult
from penny.ingest.formats.buchungstext import extract_memo, extract_payee, extract_reference
from penny.ingest.formats.utils import parse_german_amount, parse_german_date
from penny.transactions import Transaction, generate_fingerprint, number_repeated_fingerprints


class ComdirectBank(BankModule):
    """Comdirect bank - multi-section CSV format."""

    name = "Comdirect"
    bank = "comdirect"
    filename_pattern = re.compile(r"^umsaetze_(\d+)_[\d-]+(?:\(\d+\))?\.csv$")
    expected_filename_hint = (
        "umsaetze_<account-number>_YYYYMMDD-HHMM.csv "
        "(or umsaetze_<account-number>_YYYYMMDD-HHMM(1).csv)"
    )

    SECTION_PATTERNS = {
        "giro": ["Umsätze Girokonto", "Umsätze Verrechnungskonto"],
        "visa": ["Umsätze Visa-Karte"],
        "tagesgeld": ["Umsätze Tagesgeld", "Umsätze Tagesgeld PLUS-Konto"],
        "depot": ["Umsätze Depot"],
    }

    def content_signature_matches(self, content: str) -> bool:
        """Return True when the file content looks like Comdirect."""
        return any(
            marker in content for markers in self.SECTION_PATTERNS.values() for marker in markers
        )

    def match(self, source: CsvSource) -> bool:
        return bool(
            self.filename_pattern.match(source.filename)
        ) and self.content_signature_matches(source.text)

    def detect(self, source: CsvSource) -> DetectionResult:
        match = self.filename_pattern.match(source.filename)
        if match is None:
            raise ValueError(
                f"Filename does not match expected Comdirect format: {self.expected_filename_hint}"
            )

        subaccounts = [
            subtype
            for subtype, patterns in self.SECTION_PATTERNS.items()
            if any(pattern in source.text for pattern in patterns)
        ]

        return DetectionResult(
            parser_name=self.name,
            bank=self.bank,
            bank_account_number=match.group(1),
            detected_subaccounts=subaccounts,
            confidence=1.0,
        )

    def parse(self, source: CsvSource, account_id: int) -> list[Transaction]:
        """Parse Comdirect transactions."""
        if not self.filename_pattern.match(source.filename):
            raise ValueError(
                f"Filename does not match expected Comdirect format: {self.expected_filename_hint}"
            )

        transactions: list[Transaction] = []
        for section_header, section_content in self._split_sections(source.text):
            subaccount = self._detect_subaccount(section_header)
            rows = self._read_section_rows(section_content)
            header = self._find_header_row(rows)
            if header is None:
                continue
            header_index, headers = header
            for raw_row in rows[header_index + 1 :]:
                row = self._row_to_dict(headers, raw_row)
                transaction = self._parse_row(row, account_id=account_id, subaccount=subaccount)
                if transaction is not None:
                    transactions.append(transaction)
        return number_repeated_fingerprints(transactions)

    def export_date(self, source: CsvSource):
        """umsaetze_{account}_{YYYYMMDD}-{HHMM}.csv"""
        match = re.search(r"_(\d{8})-\d{4}", source.filename)
        return datetime.strptime(match.group(1), "%Y%m%d").date() if match else None

    def covered_range(self, source: CsvSource):
        """From the section header: "Zeitraum: 01.01.2026 - 01.01.2027" or "180 Tage"."""
        from datetime import timedelta

        export_day = self.export_date(source)
        explicit = re.search(r"Zeitraum: (\d\d\.\d\d\.\d{4}) - (\d\d\.\d\d\.\d{4})", source.text)
        if explicit:
            start, end = (datetime.strptime(g, "%d.%m.%Y").date() for g in explicit.groups())
            return start, end, True
        relative = re.search(r"Zeitraum: (\d+) Tage", source.text)
        if relative and export_day is not None:
            return export_day - timedelta(days=int(relative.group(1))), export_day, True
        return super().covered_range(source)

    def extract_balances(self, source: CsvSource) -> list[BalanceSnapshot]:
        """Extract one closing balance per subaccount section.

        "Neuer Kontostand" is the balance at the moment of export. Bookings can still
        arrive later that day, so the balance is dated to the end of the previous day:
        rows of this section already booked on the export day are taken back out.

        Comdirect splits long exports into pages (``..-1321.csv``, ``..-1321(1).csv``);
        a page prints "Neuer Kontostand" only for sections that have rows on it. A
        section without that line yields no snapshot; its balance is unknown, not 0.
        Rows are newest first, so only the first page holds the export-day rows that
        must be taken out; a later page's figure is a fallback (see ``page``). This
        assumes all export-day rows of a section fit on the first page (~500 rows).
        """
        # Extract date from filename: umsaetze_{account}_{YYYYMMDD}-{HHMM}.csv
        date_match = re.search(r"_(\d{8})-\d{4}", source.filename)
        if not date_match:
            return []

        export_date = datetime.strptime(date_match.group(1), "%Y%m%d").date()
        page_match = re.search(r"\((\d+)\)\.csv$", source.filename)
        page = int(page_match.group(1)) if page_match else 0
        snapshot_date = export_date - timedelta(days=1)
        transactions = self.parse(source, account_id=0)

        balances: list[BalanceSnapshot] = []

        for section_header, section_content in self._split_sections(source.text):
            subaccount = self._detect_subaccount(section_header)

            for line in section_content.split("\n"):
                if '"Neuer Kontostand"' in line:
                    balance = self._parse_balance_line(line)
                    if balance is not None:
                        booked_on_export_day = sum(
                            tx.amount_cents
                            for tx in transactions
                            if tx.subaccount_type == subaccount and tx.date >= export_date
                        )
                        balances.append(
                            BalanceSnapshot(
                                subaccount_type=subaccount,
                                balance_cents=balance - booked_on_export_day,
                                snapshot_date=snapshot_date,
                                note=f"Extracted from {source.filename}",
                                page=page,
                            )
                        )
                    break  # Only take the first "Neuer Kontostand" per section

        return balances

    def _parse_balance_line(self, line: str) -> int | None:
        """Parse balance from 'Neuer Kontostand' line.

        Format: "Neuer Kontostand";"16,94 EUR";
        Returns balance in cents, or None if parsing fails.
        """
        try:
            reader = csv.reader([line], delimiter=";")
            cells = next(reader)
            if len(cells) >= 2:
                # Format: "16,94 EUR" or "-123,45 EUR"
                balance_str = cells[1].strip()
                # Remove currency suffix
                balance_str = re.sub(r"\s*EUR\s*$", "", balance_str, flags=re.IGNORECASE)
                return parse_german_amount(balance_str)
        except Exception:
            pass
        return None

    def _split_sections(self, content: str) -> list[tuple[str, str]]:
        sections: list[tuple[str, str]] = []
        current_header: str | None = None
        current_lines: list[str] = []

        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith('"Umsätze '):
                if current_header is not None:
                    sections.append((current_header, "\n".join(current_lines)))
                current_header = next(csv.reader([line], delimiter=";"))[0].strip()
                current_lines = []
                continue

            if current_header is not None:
                current_lines.append(line)

        if current_header is not None:
            sections.append((current_header, "\n".join(current_lines)))

        return sections

    def _detect_subaccount(self, section_header: str) -> str:
        header_lower = section_header.lower()
        if "visa" in header_lower:
            return "visa"
        if "tagesgeld" in header_lower:
            return "tagesgeld"
        if "depot" in header_lower:
            return "depot"
        return "giro"

    def _read_section_rows(self, section_content: str) -> list[list[str]]:
        rows = [
            [cell.strip() for cell in row]
            for row in csv.reader(section_content.splitlines(), delimiter=";")
            if row
        ]
        return self._normalize_multiline_rows(rows)

    def _normalize_multiline_rows(self, rows: list[list[str]]) -> list[list[str]]:
        normalized: list[list[str]] = []
        pending_booking_date: str | None = None

        for row in rows:
            if self._is_date_only_row(row):
                pending_booking_date = row[0]
                continue

            if pending_booking_date is not None and row and row[0] == "neu":
                normalized.append([pending_booking_date, *row[1:]])
                pending_booking_date = None
                continue

            pending_booking_date = None
            normalized.append(row)

        return normalized

    def _is_date_only_row(self, row: list[str]) -> bool:
        if len(row) != 2 or row[1] != "":
            return False

        try:
            datetime.strptime(row[0], "%d.%m.%Y")
        except ValueError:
            return False

        return True

    def _find_header_row(self, rows: list[list[str]]) -> tuple[int, list[str]] | None:
        for index, row in enumerate(rows):
            if "Buchungstag" in row and "Umsatz in EUR" in row:
                return index, row
        return None

    def _row_to_dict(self, headers: list[str], row: list[str]) -> dict[str, str]:
        values = row + [""] * max(0, len(headers) - len(row))
        return {header: values[index].strip() for index, header in enumerate(headers)}

    def _parse_row(
        self, row: dict[str, str], *, account_id: int, subaccount: str
    ) -> Transaction | None:
        booking_date = row.get("Buchungstag", "").strip()
        amount_value = row.get("Umsatz in EUR", "").strip()
        if not booking_date or booking_date in {"Alter Kontostand", "Neuer Kontostand"}:
            return None
        if booking_date == "offen" or not amount_value:
            return None

        posting_text = row.get("Buchungstext", "").strip()
        transaction_type = row.get("Vorgang", "").strip()
        value_date_raw = (
            row.get("Wertstellung (Valuta)", "").strip()
            or row.get("Wertstellung", "").strip()
            or row.get("Umsatztag", "").strip()
        )

        date_value = parse_german_date(booking_date)
        value_date = (
            None
            if not value_date_raw or value_date_raw == "--"
            else parse_german_date(value_date_raw)
        )
        amount_cents = parse_german_amount(amount_value)

        if subaccount == "visa":
            payee = posting_text or transaction_type
            memo = posting_text or transaction_type
            reference = row.get("Referenz", "").strip() or extract_reference(posting_text)
        else:
            payee = extract_payee(posting_text) or transaction_type
            memo = extract_memo(posting_text) or transaction_type
            reference = extract_reference(posting_text)

        fingerprint = generate_fingerprint(
            account_id, subaccount, date_value, amount_cents, payee, reference
        )

        return Transaction(
            fingerprint=fingerprint,
            account_id=account_id,
            subaccount_type=subaccount,
            date=date_value,
            payee=payee,
            memo=memo,
            amount_cents=amount_cents,
            value_date=value_date,
            transaction_type=transaction_type,
            reference=reference,
            raw_buchungstext=posting_text,
            raw_row=row,
        )
