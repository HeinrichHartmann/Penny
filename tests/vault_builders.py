"""Builders for synthetic bank statements used by vault regression tests."""

from __future__ import annotations

COMDIRECT_ACCOUNT = "1000000009"


def comdirect_statement(rows: list[tuple[str, str, str]]) -> bytes:
    """Build a Comdirect giro CSV. Rows are (dd.mm.yyyy, payee, amount like '-12,00').

    Each row gets a unique reference derived from payee so fingerprints are distinct.
    """
    lines = [
        ";",
        '"Umsätze Girokonto";"Zeitraum: 01.01.2026 - 31.03.2026";',
        "",
        '"Buchungstag";"Wertstellung (Valuta)";"Vorgang";"Buchungstext";"Umsatz in EUR";',
    ]
    for day, payee, amount in rows:
        ref = payee.upper().replace(" ", "")
        text = f"Auftraggeber: {payee} Buchungstext: {payee} Ref. {ref}/1"
        kind = "Gutschrift" if not amount.startswith("-") else "Lastschrift / Belastung"
        lines.append(f'"{day}";"{day}";"{kind}";"{text}";"{amount}";')
    return ("\n".join(lines) + "\n").encode("utf-8")


def comdirect_filename(stamp: str) -> str:
    return f"umsaetze_{COMDIRECT_ACCOUNT}_{stamp}.csv"
