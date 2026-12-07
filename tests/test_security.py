"""Remote devices need a password; other websites cannot drive the dashboard."""
import pytest
from flask import Flask

from app.security import protect

PHONE = {"REMOTE_ADDR": "192.168.1.20"}
PW = "test-only-password"


@pytest.fixture
def client():
    app = Flask(__name__)
    protect(app)
    app.add_url_rule("/api/start", "start", lambda: "ok", methods=["POST"])
    app.add_url_rule("/", "home", lambda: "dashboard")
    return app.test_client()


def test_this_computer_needs_no_password(client):
    assert client.post("/api/start").status_code == 200


def test_remote_is_off_without_password(client, monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    assert client.post("/api/start", environ_base=PHONE).status_code == 403
    monkeypatch.setenv("DASHBOARD_PASSWORD", "123")  # too short counts as not set
    assert client.get("/", environ_base=PHONE).status_code == 403


def test_phone_signs_in_then_works(client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", PW)
    assert client.post("/api/start", environ_base=PHONE).status_code == 401
    assert client.get("/", environ_base=PHONE).status_code == 302
    assert client.post("/login", data={"password": "nope"}, environ_base=PHONE).status_code == 401
    assert client.post("/login", data={"password": PW}, environ_base=PHONE).status_code == 302
    assert client.post("/api/start", environ_base=PHONE).status_code == 200


def test_repeated_wrong_passwords_lock_the_device(client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", PW)
    monkeypatch.setattr("app.security.time.sleep", lambda s: None)
    for _ in range(5):
        client.post("/login", data={"password": "nope"}, environ_base=PHONE)
    assert client.post("/login", data={"password": PW}, environ_base=PHONE).status_code == 429


def test_other_websites_cannot_send_commands(client):
    assert client.post("/api/start", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/start", headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/start", headers={"Origin": "http://localhost"}).status_code == 200
