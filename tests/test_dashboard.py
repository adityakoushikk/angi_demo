import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.dashboard import create_dashboard, FIXTURE
from app.db import Database
from app.demo import seed_examples
from app.mailer import MailSettings
from app.main import create_public_app

KEY = "local-test-key-only"
LOCAL = {"X-Local-Request":"1"}


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "admin.db")
    d.initialize(json.loads(FIXTURE.with_name("tenants.json").read_text()))
    return d


def client(db, mail=None):
    mail = mail or MailSettings()
    public = create_public_app(db, KEY, mail, start_worker=False)
    admin = create_dashboard(db, KEY, mail, public)
    return TestClient(admin, base_url="http://127.0.0.1:8001")


def test_local_dashboard_state_and_receipt(db):
    with client(db) as http:
        assert http.get("/").status_code == 200
        assert http.get("/static/app.js").status_code == 200
        state = http.get("/api/dashboard", headers=LOCAL)
        assert state.status_code == 200 and KEY not in state.text
        assert state.json()["mode"] == "preview"
        assert len(state.json()["tenants"]) == 3
        assert http.get("/api/key", headers=LOCAL).text == KEY
        assert state.headers["Cache-Control"] == "no-store"
        for dup in ["false", "true"]:
            result = http.post("/api/simulate", headers=LOCAL, json=state.json()["fixture"])
            assert result.status_code == 200
            assert result.headers["X-Lead-Duplicate"] == dup
            assert result.text == "<success>job number 1</success>"
        assert http.get("/api/dashboard", headers=LOCAL).json()["leads"][0]["duplicate_count"] == 1
        assert http.post("/api/simulate", headers=LOCAL, json={}).status_code == 422


@pytest.mark.parametrize("headers", [
    {}, {**LOCAL, "Origin":"https://example.com"}, {**LOCAL, "X-Forwarded-For":"127.0.0.1"},
    {**LOCAL, "Host":"example.com"},
])
def test_dashboard_rejects_other_origins_and_proxy_headers(db, headers):
    with client(db) as http:
        for path in ["/api/key","/api/dashboard"]:
            assert http.get(path, headers=headers).status_code in {400,403}
        assert http.post("/api/simulate", headers=headers, json={}).status_code in {400,403}


def test_confirmation_required_in_live_mode(db):
    mail=MailSettings(mode="resend", resend_api_key="test-only")
    with pytest.raises(ValueError):
        seed_examples(db, mail)
    with client(db, mail) as http:
        assert http.post("/api/simulate",headers=LOCAL,json=json.loads(FIXTURE.read_text())).status_code==400
        assert db.list_leads()==[]


def test_sample_inbox_is_repeatable_and_has_retries(db):
    ids = seed_examples(db, MailSettings())
    assert len(ids)==9
    assert seed_examples(db, MailSettings()) == ids
    assert sum(lead["duplicate_count"] for lead in db.list_leads())==2


def test_approved_tunnel_is_shown_with_full_path(db):
    with client(db) as http, patch("app.dashboard.public_base", return_value="https://demo.example.com"):
        url = http.get("/api/tunnel",headers=LOCAL).json()["url"]
        assert url == "https://demo.example.com/api/leads/angi"


def test_review_is_private_and_replay_preserves_review_status(db):
    with client(db) as http:
        state = http.get("/api/dashboard", headers=LOCAL).json()
        assert state["repeat_window_days"] == 45
        assert state["tenants"][2]["service_zips"] == ["87111", "87122"]
        assert http.get("/static/webhook.js").status_code == 200
        first = dict(state["fixture"], ALAccountId="345678")
        result = http.post("/api/simulate", headers=LOCAL, json=first)
        assert result.headers["X-Lead-Repeat"] == "false"
        assert result.headers["X-Credit-Review"] == "true"
        repeat = dict(first, CorrelationId="second")
        response = http.post("/api/simulate", headers=LOCAL, json=repeat)
        assert response.headers["X-Lead-Repeat"] == "true"
        assert response.headers["X-Lead-Duplicate"] == "false"
        assert response.headers["X-Credit-Review"] == "true"
        path = "/api/reviews/2/reviewed"
        assert http.post(path).status_code == 403
        assert http.post(path, headers={**LOCAL, "Origin": "https://other.example.com"}).status_code == 403
        assert http.post("/api/reviews/999/reviewed", headers=LOCAL).status_code == 404
        assert http.post(path, headers=LOCAL).json() == {"status": "reviewed"}
        replay = http.post("/api/simulate", headers=LOCAL, json=repeat)
        assert replay.headers["X-Lead-Duplicate"] == "true"
        assert replay.headers["X-Lead-Repeat"] == "true"
        lead, earlier = http.get("/api/dashboard", headers=LOCAL).json()["leads"]
        assert lead["rebate"]["status"] == "reviewed"
        assert lead["email"]["status"] == "suppressed"
        assert earlier["email"]["status"] == "pending"
        assert http.post("/api/reviews/2/open", headers=LOCAL).json() == {"status": "open"}
    public = create_public_app(db, KEY, MailSettings(), start_worker=False)
    with TestClient(public) as http:
        assert http.post(path, headers=LOCAL).status_code == 404
