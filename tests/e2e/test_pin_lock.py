"""The optional PIN lock in front of the web UI and API."""

from fastapi.testclient import TestClient

from penny import pin_lock
from penny.server import app


def test_no_pin_serves_everyone(monkeypatch):
    monkeypatch.delenv("PENNY_PIN", raising=False)
    assert TestClient(app).get("/api/accounts").status_code == 200


def test_pin_unlocks_once_and_the_cookie_keeps_it_open(monkeypatch):
    monkeypatch.setenv("PENNY_PIN", "424242")
    client = TestClient(app, follow_redirects=False)
    assert client.get("/api/accounts").status_code == 401
    page = client.get("/")
    assert page.status_code == 303 and page.headers["location"] == "/unlock"
    assert 'inputmode="numeric"' in client.get("/unlock").text

    assert client.post("/unlock", data={"pin": "000000"}).status_code == 401
    assert client.get("/api/accounts").status_code == 401

    unlocked = client.post("/unlock", data={"pin": "424242"})
    assert unlocked.status_code == 303
    assert client.get("/api/accounts").status_code == 200

    monkeypatch.setenv("PENNY_PIN", "131313")  # a new PIN locks old cookies out
    assert client.get("/api/accounts").status_code == 401


def test_repeated_wrong_pins_lock_out_for_a_while(monkeypatch):
    monkeypatch.setenv("PENNY_PIN", "424242")
    monkeypatch.setattr(pin_lock, "_failures", 0)
    monkeypatch.setattr(pin_lock, "_locked_until", 0.0)
    client = TestClient(app, follow_redirects=False)
    for _ in range(pin_lock.MAX_FAILURES):
        client.post("/unlock", data={"pin": "111111"})
    assert client.post("/unlock", data={"pin": "424242"}).status_code == 429


def test_generated_pins_have_six_digits():
    pin = pin_lock.generate_pin()
    assert len(pin) == 6 and pin.isdigit()
