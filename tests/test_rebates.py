"""Receipt retries, repeat customers and service-area checks in a temporary DB."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

from app.db import Database


TENANTS = [
    {"angi_account_id": "123456", "name": "Sparkle Cleaning", "reply_to": "clean@example.com",
     "service_zips": ["46203", "01234"]},
    {"angi_account_id": "789012", "name": "Denver Plumbing", "reply_to": "pipes@example.com"},
]


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    database.initialize(TENANTS)
    return database


@pytest.fixture
def lead():
    path = Path(__file__).resolve().parents[1] / "fixtures" / "lead.json"
    return json.loads(path.read_text(encoding="utf-8"))


def submit(db, payload, mode="preview"):
    return db.ingest(payload, mode=mode, sender="office@example.com")


@pytest.mark.parametrize(("changes", "matched_on"), [
    ({"PhoneNumber": "+1 (555) 433-2646", "Email": "other@example.com"}, ["phone"]),
    ({"PhoneNumber": "3175550101", "Email": "  Bob.BUILDER@Example.com "}, ["email"]),
    ({"PhoneNumber": "555-433-2646", "Email": "BOB.builder@example.com"}, ["phone", "email"]),
])
def test_repeat_contact_gets_new_receipt_but_no_second_intro(db, lead, changes, matched_on):
    original_id, created = submit(db, lead)
    assert created
    assert submit(db, lead) == (original_id, False)
    original, = db.list_leads()
    assert original["rebate"] is None
    assert original["duplicate_count"] == 1

    repeat = {**lead, **changes, "CorrelationId": "second-request"}
    repeat_id, created = submit(db, repeat)
    assert created and repeat_id != original_id
    assert submit(db, repeat) == (repeat_id, False)
    flagged, unchanged = db.list_leads()
    assert unchanged == original
    assert flagged["id"] == repeat_id
    assert flagged["payload"] == repeat
    assert flagged["duplicate_count"] == 1
    assert flagged["original_lead_id"] == original_id
    assert flagged["rebate"]["status"] == "open"
    assert flagged["rebate"]["reasons"] == ["duplicate"]
    assert sorted(flagged["rebate"]["matched_on"]) == sorted(matched_on)
    assert flagged["rebate"]["window_days"] == 45
    assert flagged["email"]["status"] == "suppressed"
    assert flagged["email"]["attempts"] == 0
    assert flagged["first_outreach_at"] is None
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("SELECT lead_id FROM email_outbox").fetchall() == [(original_id,)]
        assert conn.execute("SELECT lead_id FROM rebate_candidates").fetchall() == [(repeat_id,)]


def test_same_contact_and_request_id_are_independent_across_accounts(db, lead):
    submit(db, lead)
    other = {**lead, "ALAccountId": "789012"}
    other["PostalAddress"] = {**lead["PostalAddress"], "PostalCode": "90210"}
    submit(db, other)
    rows = db.list_leads()
    assert len(rows) == 2
    for row in rows:
        assert row["original_lead_id"] is None
        assert row["rebate"] is None
        assert row["email"]["status"] == "pending"


@pytest.mark.parametrize(("days", "extra_seconds"), [(45, 0), (45, 1), (30, 0), (30, 1)])
def test_window_includes_exact_cutoff(tmp_path, monkeypatch, lead, days, extra_seconds):
    db = Database(tmp_path / "timed.sqlite3", duplicate_days=days)
    db.initialize(TENANTS)
    now = 1_800_000_000.0
    monkeypatch.setattr("app.db.time", lambda: now)
    original_id, _ = submit(db, lead)
    now += days * 86400 + extra_seconds
    submit(db, {**lead, "CorrelationId": "later"})
    later, _ = db.list_leads()
    if extra_seconds:
        assert later["original_lead_id"] is None
        assert later["rebate"] is None
        assert later["email"]["status"] == "pending"
    else:
        assert later["original_lead_id"] == original_id
        assert later["rebate"]["window_days"] == days
        assert later["email"]["status"] == "suppressed"


def test_service_area_and_repeat_can_share_one_review(db, lead):
    lead["PostalAddress"]["PostalCode"] = "01234-1234"
    submit(db, lead)
    home, = db.list_leads()
    assert home["rebate"] is None

    outside = {**lead, "PostalAddress": {**lead["PostalAddress"], "PostalCode": "90210"}}
    repeat = {**outside, "CorrelationId": "repeat"}
    repeat_id, _ = submit(db, repeat)
    assert submit(db, repeat) == (repeat_id, False)
    flagged, _ = db.list_leads()
    assert sorted(flagged["rebate"]["reasons"]) == ["duplicate", "out_of_area"]
    assert flagged["email"]["status"] == "suppressed"
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("SELECT lead_id FROM rebate_candidates").fetchall() == [(repeat_id,)]

    submit(db, {**outside, "CorrelationId": "different", "PhoneNumber": "3175550111",
                "Email": "new@example.com"})
    new = db.list_leads()[0]
    assert new["rebate"]["reasons"] == ["out_of_area"]
    assert new["rebate"]["matched_on"] == []
    assert new["original_lead_id"] is None
    assert new["email"]["status"] == "pending"


def test_preview_is_not_an_outreach_attempt(db, lead):
    submit(db, lead)
    now = db.list_leads()[0]["received_at"] + 1
    job = db.claim("preview", now)
    assert db.finish(job, status="preview", now=now)
    assert db.list_leads()[0]["first_outreach_at"] is None


@pytest.mark.parametrize("mode", ["smtp", "resend"])
def test_first_attempt_survives_failed_attempt_and_retry(db, lead, mode):
    # Exercise job state transitions only. No transport is started.
    submit(db, lead, mode=mode)
    row, = db.list_leads()
    assert row["first_outreach_at"] is None
    start = row["received_at"] + 1
    job = db.claim(mode, start)
    assert db.list_leads()[0]["first_outreach_at"] == start
    assert db.finish(job, status="pending", now=start + 1, error="timeout", retry_at=start + 30)
    retry = db.claim(mode, start + 30)
    assert db.finish(retry, status="accepted", now=start + 31, provider_id="test-only")
    sent, = db.list_leads()
    assert sent["first_outreach_at"] == start
    assert sent["email"]["accepted_at"] == start + 31


def test_simultaneous_new_ids_for_one_contact_create_one_intro(db, lead):
    gate = Barrier(4, timeout=10)

    def submit_at_once(i):
        gate.wait()
        return submit(db, {**lead, "CorrelationId": f"request-{i}"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(submit_at_once, range(4)))
    assert all(created for _, created in outcomes)
    assert len({lead_id for lead_id, _ in outcomes}) == 4
    rows = db.list_leads()
    assert len(rows) == 4
    assert sum(row["rebate"] is not None for row in rows) == 3
    assert sorted(row["email"]["status"] for row in rows) == ["pending"] + ["suppressed"] * 3


def test_review_write_failure_rolls_back_new_lead(db, lead):
    submit(db, lead)
    original = db.list_leads()
    with closing(sqlite3.connect(db.path)) as conn:
        conn.execute("""CREATE TRIGGER reject_review BEFORE INSERT ON rebate_candidates
                        BEGIN SELECT RAISE(ABORT, 'review unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="review unavailable"):
        submit(db, {**lead, "CorrelationId": "repeat"})
    assert db.list_leads() == original


def test_review_decision_and_evidence_survive_retry_and_service_area_change(db, lead):
    lead["PostalAddress"]["PostalCode"] = "90210"
    review_id, _ = submit(db, lead)
    assert db.review(review_id, reviewed=True)
    review = db.list_leads()[0]["rebate"]
    assert review["status"] == "reviewed"
    assert review["outside_service_zips"] == TENANTS[0]["service_zips"]

    reopened = Database(db.path, duplicate_days=30)
    reopened.initialize([{**TENANTS[0], "service_zips": ["90210"]}])
    assert submit(reopened, lead) == (review_id, False)
    assert reopened.list_leads()[0]["rebate"] == review
    assert reopened.review(review_id, reviewed=False)
    assert reopened.list_leads()[0]["rebate"]["status"] == "open"


def test_empty_normalized_phones_do_not_link_unrelated_people(db, lead):
    submit(db, {**lead, "PhoneNumber": "N/A"})
    submit(db, {**lead, "PhoneNumber": "-", "Email": "other@example.com", "CorrelationId": "new"})
    latest, _ = db.list_leads()
    assert latest["rebate"] is None
    assert latest["email"]["status"] == "pending"
