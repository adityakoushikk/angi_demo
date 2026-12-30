"""Exercise the private reset with disposable databases and no mail worker."""

import json
import sqlite3
from contextlib import closing
from time import time

import pytest
from fastapi.testclient import TestClient

from app.dashboard import FIXTURE, create_dashboard
from app.db import Database
from app.demo import seed_examples
from app.mailer import MailSettings
from app.main import create_public_app

CLEAR = "/api/leads/clear"
LOCAL = {"X-Local-Request": "1"}
KEY = "test-only-dashboard-key"


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "demo.sqlite3")
    db.initialize(json.loads(FIXTURE.with_name("tenants.json").read_text()))
    return db


@pytest.fixture
def http(db):
    mail = MailSettings()
    ids = seed_examples(db, mail)
    public = create_public_app(db, KEY, mail, start_worker=False)
    dashboard = create_dashboard(db, KEY, mail, public, sample_ids=ids)
    with TestClient(dashboard, base_url="http://127.0.0.1:8001") as client:
        yield client


def state(http):
    return http.get("/api/dashboard", headers=LOCAL).json()


def request_body(http):
    return {"confirm": "CLEAR", "snapshot": state(http)["clear_snapshot"]}


def test_reset_backs_up_all_records_and_reuses_first_job_without_sample_label(db, http):
    initial = state(http)
    first = initial["leads"][0]["payload"]
    repeat = dict(first, CorrelationId="repeat-before-reset")
    db.ingest(repeat, mode="preview", sender="demo@example.com")
    before = state(http)
    assert before["leads"][0]["rebate"]["reasons"] == ["duplicate"]
    assert 1 in before["sample_ids"]

    result = http.post(CLEAR, headers=LOCAL, json=request_body(http))
    assert result.status_code == 200
    assert result.json()["cleared"] == len(before["leads"])
    path = db.path.parent / result.json()["backup"]
    assert path.resolve().is_relative_to((db.path.parent / "backups").resolve())
    assert path.is_file()
    assert path.stat().st_mode & 0o077 == 0
    assert Database(path).list_leads() == before["leads"]

    after = state(http)
    assert after["leads"] == after["sample_ids"] == []
    assert after["tenants"] == before["tenants"]
    assert http.get("/api/key", headers=LOCAL).text == KEY
    assert db.claim("preview", time()) is None
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM rebate_candidates").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0] == 0

    fresh = http.post("/api/simulate", headers=LOCAL, json=first)
    assert fresh.headers["X-Lead-Id"] == "1"
    assert fresh.headers["X-Lead-Duplicate"] == fresh.headers["X-Lead-Repeat"] == "false"
    assert state(http)["sample_ids"] == []


def test_only_local_confirmed_post_can_clear(db, http):
    body = request_body(http)
    before = db.list_leads()
    public = create_public_app(db, KEY, MailSettings(), start_worker=False)
    with TestClient(public) as remote:
        headers = {**LOCAL, "X-API-KEY": KEY}
        assert remote.post(CLEAR, headers=headers, json=body).status_code == 404
    assert http.get(CLEAR, headers=LOCAL).status_code == 405
    for headers in ({}, {**LOCAL, "Origin": "https://other.example.com"},
                    {**LOCAL, "X-Forwarded-For": "127.0.0.1"}):
        assert http.post(CLEAR, headers=headers, json=body).status_code == 403
    assert http.post(CLEAR, headers=LOCAL, json=dict(body, confirm="")).status_code == 400
    assert db.list_leads() == before


@pytest.mark.parametrize("retry", [False, True])
def test_stale_confirmation_cannot_remove_new_arrival_or_retry(db, http, retry):
    body = request_body(http)
    current = state(http)
    incoming = current["leads"][0]["payload"] if retry else current["fixture"]
    db.ingest(incoming, mode="preview", sender="demo@example.com")
    before = db.list_leads()
    assert http.post(CLEAR, headers=LOCAL, json=body).status_code == 409
    assert db.list_leads() == before


def test_worker_can_finish_after_clear_is_blocked(db, http):
    claimed = db.claim("preview", time())
    assert claimed
    before = db.list_leads()
    assert http.post(CLEAR, headers=LOCAL, json=request_body(http)).status_code == 409
    assert db.list_leads() == before
    assert db.finish(claimed, status="preview", now=time())


@pytest.mark.parametrize("failure", ["backup", "delete"])
def test_reset_failure_keeps_all_records(db, http, failure):
    if failure == "backup":
        (db.path.parent / "backups").write_text("Cannot create directory here")
    else:
        with closing(sqlite3.connect(db.path)) as conn, conn:
            conn.execute("""CREATE TRIGGER block_clear BEFORE DELETE ON leads
                            BEGIN SELECT RAISE(ABORT, 'clear failed'); END""")
    before = state(http)
    result = http.post(CLEAR, headers=LOCAL, json=request_body(http))
    assert result.status_code == 503
    assert state(http)["leads"] == before["leads"]
    assert state(http)["sample_ids"] == before["sample_ids"]
