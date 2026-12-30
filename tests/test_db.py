"""Exercise the real SQLite constraints with independent connections per operation."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from time import time

import pytest

from app.db import Database, UnknownTenant


TENANT = {"angi_account_id": "001", "name": "Sparkle Cleaning", "reply_to": "a@example.com"}
PAYLOAD = {
    "ALAccountId": "001",
    "CorrelationId": "request-123",
    "FirstName": "Bob",
    "LastName": "Builder",
    "Email": "bob@example.com",
    "Category": "Indianapolis – House Cleaning",
    "Urgency": "This Week",
    "Source": "Angi",
    "Description": "Looking for a recurring clean.",
}


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    database.initialize([TENANT])
    return database


def enqueue(db):
    return db.ingest(PAYLOAD, mode="preview", sender="office@example.com")


def test_failed_outbox_insert_rolls_back_lead(db):
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("""CREATE TRIGGER reject BEFORE INSERT ON email_outbox
                        BEGIN SELECT RAISE(ABORT, 'outbox unavailable'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="outbox unavailable"):
            enqueue(db)
        assert conn.execute("SELECT count(*) FROM leads").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM email_outbox").fetchone()[0] == 0


def race(fn, count=6):
    gate = Barrier(count, timeout=10)

    def invoke(_):
        gate.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(invoke, range(count)))


def test_concurrent_retries_create_one_lead_and_one_job(db):
    outcomes = race(lambda: enqueue(db))
    assert outcomes.count((1, True)) == 1
    assert outcomes.count((1, False)) == 5
    lead, = db.list_leads()
    assert lead["duplicate_count"] == 5
    assert lead["payload"] == PAYLOAD
    now = time()
    jobs = race(lambda: db.claim("preview", now))
    assert sum(job is not None for job in jobs) == 1


def test_restart_keeps_original_message_and_delivery_mode(db):
    enqueue(db)
    original = db.list_leads()[0]["email"]
    reopened = Database(db.path)
    reopened.initialize([{**TENANT, "name": "Updated name", "reply_to": "other@example.com"}])
    assert enqueue(reopened) == (1, False)
    assert reopened.list_leads()[0]["email"] == original
    now = time()
    assert reopened.claim("resend", now) is None
    assert reopened.claim("smtp", now) is None
    job = reopened.claim("preview", now)
    assert job["id"] == original["id"]
    assert reopened.finish(job, status="preview", now=now)
    assert reopened.claim("preview", now + 1000) is None


def test_expired_lease_resumes_without_allowing_stale_completion(db):
    db.ingest(PAYLOAD, mode="resend", sender="office@example.com")
    now = time()
    first = db.claim("resend", now)
    assert first["attempts"] == 1
    assert first["reclaimed"] is False
    assert db.claim("resend", now + 89) is None
    second = Database(db.path).claim("resend", now + 90)
    assert second["attempts"] == 2
    assert second["reclaimed"] is True
    assert second["id"] == first["id"]
    assert not db.finish(first, status="failed", now=now + 91, error="stale")
    assert db.finish(second, status="accepted", now=now + 92, provider_id="provider-1")
    assert not db.finish(second, status="failed", now=now + 93, error="late")
    assert db.claim("resend", now + 1000) is None
    final = db.list_leads()[0]["email"]
    assert final["accepted_at"] == now + 92
    assert final["provider_id"] == "provider-1"
    assert final["last_error_code"] is None


def test_retry_schedule_survives_restart_and_failure_is_terminal(db):
    enqueue(db)
    now = time()
    job = db.claim("preview", now)
    assert db.finish(job, status="pending", now=now, error="timeout", retry_at=now + 30)
    reopened = Database(db.path)
    assert reopened.claim("preview", now + 29) is None
    retry = reopened.claim("preview", now + 30)
    assert retry["id"] == job["id"]
    assert retry["reclaimed"] is False
    assert retry["attempts"] == 2
    assert reopened.finish(retry, status="failed", now=now + 31, error="invalid_sender")
    assert reopened.claim("preview", now + 999) is None
    assert reopened.list_leads()[0]["email"]["last_error_code"] == "invalid_sender"


def test_removed_account_cannot_route_new_leads_but_keeps_history(db):
    enqueue(db)
    db.initialize([{**TENANT, "angi_account_id": "002"}])
    assert [t["angi_account_id"] for t in db.tenants()] == ["002"]
    with pytest.raises(UnknownTenant):
        db.ingest({**PAYLOAD, "CorrelationId": "new"}, mode="preview", sender="a@example.com")
    lead, = db.list_leads()
    assert lead["angi_account_id"] == "001"
