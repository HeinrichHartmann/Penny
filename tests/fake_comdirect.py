"""A synthetic Comdirect bank that writes exports shaped like the real ones.

The real export format, as observed:

- One file holds a section per subaccount ("Umsätze Girokonto", "Umsätze
  Visa-Karte (Kreditkarte)", "Umsätze Depot"), newest rows first.
- Long exports are paginated: ``umsaetze_<acct>_<YYYYMMDD>-<HHMM>.csv``, then
  ``...(1).csv``, ``...(2).csv``. Every page repeats every section header; a
  section with no rows on a page says "Keine Umsätze vorhanden.".
- "Neuer Kontostand" (the balance at the moment of export) is printed only on
  pages where that section has rows. The depot never has one.
- Bookings keep arriving during the export day, so rows dated on the export day
  are only partly present.

No real account data is used; all rows are generated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

ACCOUNT = "1000000009"  # made up
CASH = ("giro", "visa")

_SECTION_TITLES = {
    "giro": '"Umsätze Girokonto"',
    "visa": '"Umsätze Visa-Karte (Kreditkarte)"',
    "depot": '"Umsätze Depot"',
}
_COLUMNS = {
    "giro": '"Buchungstag";"Wertstellung (Valuta)";"Vorgang";"Buchungstext";"Umsatz in EUR";',
    "visa": '"Buchungstag";"Umsatztag";"Vorgang";"Referenz";"Buchungstext";"Umsatz in EUR";',
    "depot": (
        '"Buchungstag";"Geschäftstag";"Stück / Nom.";"Bezeichnung";"WKN";"Währung";'
        '"Ausführungskurs";"Umsatz in EUR";'
    ),
}


def euro(cents: int) -> str:
    """Format cents the German way: -1.234,56."""
    sign = "-" if cents < 0 else ""
    whole, rest = divmod(abs(cents), 100)
    return f"{sign}{whole:,}".replace(",", ".") + f",{rest:02d}"


def _day(d: date) -> str:
    return d.strftime("%d.%m.%Y")


@dataclass(frozen=True)
class Row:
    subaccount: str
    day: date
    cents: int
    ref: int
    # Rows on an export day with early=False are booked after that export was made.
    early: bool = True

    def line(self) -> str:
        d = _day(self.day)
        amount = euro(self.cents)
        if self.subaccount == "giro":
            kind = "Gutschrift" if self.cents > 0 else "Lastschrift / Belastung"
            text = f"Auftraggeber: SHOP{self.ref} Buchungstext: SHOP{self.ref} Ref. R{self.ref}/1"
            return f'"{d}";"{d}";"{kind}";"{text}";"{amount}";'
        if self.subaccount == "visa":
            return (
                f'"{d}";"{d}";"Kartenumsatz";"{700000 + self.ref}";" CARD{self.ref} ";"{amount}";'
            )
        return f'"{d}";"{d}";"1,000";"FUND {self.ref}";"A0{self.ref:04d}";"EUR";"10,00";"{amount}";'


@dataclass
class FakeComdirect:
    """A bank holding the true history of one Comdirect account."""

    opening: dict[str, int] = field(default_factory=lambda: {"giro": 100_000, "visa": -5_000})
    start: date = date(2026, 1, 1)
    rows: list[Row] = field(default_factory=list)
    _next_ref: int = 1

    def book(self, subaccount: str, day: date, cents: int, *, early: bool = True) -> Row:
        row = Row(subaccount, day, cents, self._next_ref, early)
        self._next_ref += 1
        self.rows.append(row)
        return row

    def balance(self, subaccount: str, at_end_of: date) -> int:
        """True balance of a subaccount at the end of a day."""
        return self.opening.get(subaccount, 0) + sum(
            r.cents for r in self.rows if r.subaccount == subaccount and r.day <= at_end_of
        )

    def cash_balance(self, at_end_of: date) -> int:
        return sum(self.balance(s, at_end_of) for s in CASH)

    def visible(self, export_day: date, since: date) -> list[Row]:
        """Rows an export made on `export_day` shows for the window starting `since`."""
        return [
            r for r in self.rows if since <= r.day < export_day or (r.day == export_day and r.early)
        ]

    def export(
        self, export_day: date, *, since: date | None = None, page_size: int = 500
    ) -> list[tuple[str, bytes]]:
        """Return the export's pages as (filename, bytes), as the bank would."""
        since = since or self.start
        shown = self.visible(export_day, since)
        by_section = {
            s: sorted((r for r in shown if r.subaccount == s), key=lambda r: r.day, reverse=True)
            for s in ("giro", "visa", "depot")
        }
        pages = max(1, *(-(-len(v) // page_size) for v in by_section.values()))
        at_export = {
            s: self.balance(s, export_day - timedelta(days=1))
            + sum(r.cents for r in by_section[s] if r.day == export_day)
            for s in CASH
        }
        before = {s: self.balance(s, since - timedelta(days=1)) for s in CASH}
        stamp = f"umsaetze_{ACCOUNT}_{export_day:%Y%m%d}-1321"
        files = []
        for page in range(pages):
            lines = [";"]
            for section, title in _SECTION_TITLES.items():
                chunk = by_section[section][page * page_size : (page + 1) * page_size]
                period = f'"Zeitraum: {_day(since)} - {_day(export_day)}";'
                lines.append(f"{title};{period}")
                if not chunk:
                    lines += ["", '"Keine Umsätze vorhanden.";', ""]
                    continue
                if section in CASH:
                    lines.append(f'"Neuer Kontostand";"{euro(at_export[section])} EUR";')
                lines += ["", _COLUMNS[section]]
                lines += [r.line() for r in chunk]
                lines.append("")
                if section in CASH:
                    lines += [f'"Alter Kontostand";"{euro(before[section])} EUR";', ""]
            name = f"{stamp}.csv" if page == 0 else f"{stamp}({page}).csv"
            files.append((name, ("\n".join(lines) + "\n").encode("utf-8")))
        return files
