"""Identical-looking bookings in one file are kept; overlapping files still dedupe.

Sparkasse rows carry no bank reference, so two transfers of the same amount to
the same payee on the same day share date, amount and payee. Both are real.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from penny.ingest.formats.camt_v8 import CamtV8Parser

HEADER = (
    '"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";'
    '"Glaeubiger ID";"Mandatsreferenz";"Kundenreferenz (End-to-End)";"Sammlerreferenz";'
    '"Lastschrift Ursprungsbetrag";"Auslagenersatz Ruecklastschrift";'
    '"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";"BIC (SWIFT-Code)";"Betrag";'
    '"Waehrung";"Info"'
)
IBAN = "DE89370400440532013000"


def row(day: str, purpose: str, payee: str, amount: str) -> str:
    return (
        f'"{IBAN}";"{day}";"{day}";"ONLINE-UEBERWEISUNG";"{purpose}";"";"";"";"";"";"";'
        f'"{payee}";"DE12500105170123456789";"INGDDEFF";"{amount}";"EUR";"Umsatz gebucht"'
    )


TRANCHE_1 = row("21.09.26", "Invoice 17 - Tranche 1/3", "Example Venue GmbH", "-25000,00")
TRANCHE_2 = row("21.09.26", "Invoice 17 - Tranche 2/3", "Example Venue GmbH", "-25000,00")
LATER = row("30.09.26", "Office supplies", "Example Office KG", "-12,50")
TRANCHE_3 = row("22.09.26", "Invoice 17 - Tranche 3/3", "Example Venue GmbH", "-10273,44")


def csv(*rows: str) -> str:
    return "\r\n".join([HEADER, *rows]) + "\r\n"


def test_two_equal_transfers_on_one_day_are_both_parsed():
    txs = CamtV8Parser().parse(csv(TRANCHE_2, TRANCHE_1, TRANCHE_3), account_id=1)
    assert len({tx.fingerprint for tx in txs}) == 3


def test_the_first_of_equal_rows_keeps_its_plain_fingerprint():
    (single,) = CamtV8Parser().parse(csv(TRANCHE_1), account_id=1)
    first, _second = CamtV8Parser().parse(csv(TRANCHE_1, TRANCHE_2), account_id=1)
    assert first.fingerprint == single.fingerprint


def test_overlapping_exports_keep_both_and_do_not_double(fresh_runtime):
    from penny.server import app

    with TestClient(app) as client:
        # An early export saw one tranche, a later one sees both plus the third.
        for name, content in [
            ("20260921-12345678-umsatz-camt52v8.CSV", csv(TRANCHE_2)),
            ("20260926-12345678-umsatz-camt52v8.CSV", csv(TRANCHE_3, TRANCHE_2, TRANCHE_1)),
            ("20261001-12345678-umsatz-camt52v8.CSV", csv(LATER, TRANCHE_3, TRANCHE_2, TRANCHE_1)),
        ]:
            response = client.post("/api/import", files={"file": (name, content.encode())})
            assert response.is_success, response.text

        listed = client.get(
            "/api/transactions",
            params={"from": "2026-01-01", "to": "2026-12-31", "neutralize": "false"},
        ).json()
        assert sorted(t["amount_cents"] for t in listed["transactions"]) == [
            -2500000,
            -2500000,
            -1027344,
            -1250,
        ]

        assert client.post("/api/rebuild").is_success
        listed = client.get(
            "/api/transactions",
            params={"from": "2026-01-01", "to": "2026-12-31", "neutralize": "false"},
        ).json()
        assert listed["count"] == 4
