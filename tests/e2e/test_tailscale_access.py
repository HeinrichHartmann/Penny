"""The optional Tailscale user check in front of every route."""

from fastapi.testclient import TestClient

from penny.server import app


def test_no_allow_list_serves_everyone(monkeypatch):
    monkeypatch.delenv("PENNY_ALLOWED_USERS", raising=False)
    assert TestClient(app).get("/api/accounts").status_code == 200


def test_allow_list_blocks_unknown_and_anonymous_users(monkeypatch):
    monkeypatch.setenv("PENNY_ALLOWED_USERS", "owner@github, partner@github")
    client = TestClient(app)
    assert client.get("/api/accounts").status_code == 403
    guest = {"Tailscale-User-Login": "guest@example.com"}
    assert client.get("/api/accounts", headers=guest).status_code == 403
    assert client.get("/", headers=guest).status_code == 403
    owner = {"Tailscale-User-Login": "owner@github"}
    assert client.get("/api/accounts", headers=owner).status_code == 200
    partner = {"Tailscale-User-Login": "partner@github"}
    assert client.get("/api/accounts", headers=partner).status_code == 200
