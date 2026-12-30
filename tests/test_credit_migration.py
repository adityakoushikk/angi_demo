"""Upgrade a pre-review database without changing historical deliveries."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

import pytest

from app.db import Database


# Frozen from 0f350f6 so changes to the current schema cannot mask migration bugs.
LEGACY_SCHEMA = """
CREATE TABLE tenants (
    id INTEGER PRIMARY KEY, angi_account_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL, reply_to TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE leads (
    id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    angi_account_id TEXT NOT NULL, correlation_id TEXT NOT NULL, received_at REAL NOT NULL,
    source TEXT NOT NULL, category TEXT NOT NULL, urgency TEXT NOT NULL, payload_json TEXT NOT NULL,
    duplicate_count INTEGER NOT NULL DEFAULT 0, UNIQUE (angi_account_id, correlation_id)
);
CREATE TABLE email_outbox (
    id TEXT PRIMARY KEY NOT NULL, lead_id INTEGER UNIQUE NOT NULL REFERENCES leads(id),
    created_at REAL NOT NULL, mode TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL,
    subject TEXT NOT NULL, body TEXT NOT NULL, reply_to TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sending', 'accepted', 'preview', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL, lease_until REAL,
    accepted_at REAL, provider_id TEXT, last_error_code TEXT
);
CREATE INDEX outbox_due ON email_outbox(mode, status, next_attempt_at);
"""


@pytest.mark.parametrize(("shared_field", "phone", "email", "original_id"), [
    ("Email", "3175550123", "new@example.com", 1),
    ("PhoneNumber", "3175550100", "mary@example.com", 2),
])
def test_existing_deliveries_survive_upgrade_and_contacts_match_new_requests(
    tmp_path, shared_field, phone, email, original_id
):
    db = Database(tmp_path / "legacy.sqlite3")
    tenant = {"angi_account_id": "123456", "name": "Sparkle", "reply_to": "a@example.com"}
    sample = json.loads((Path(__file__).parents[1] / "fixtures/lead.json").read_text())
    accepted = dict(sample, CorrelationId="old-live", PhoneNumber="(317) 555-0123")
    preview = dict(sample, CorrelationId="old-preview", Email="Mary@Example.com",
                   PhoneNumber="3175550199")
    # Old leads already overlapped. An upgrade must not open historical reviews.
    preview[shared_field] = accepted[shared_field]
    start = time() - 2 * 86400
    with closing(sqlite3.connect(db.path)) as conn, conn:
        conn.executescript(LEGACY_SCHEMA)
        conn.execute("INSERT INTO tenants VALUES (1, :angi_account_id, :name, :reply_to, 1)", tenant)
        for i, payload in enumerate((accepted, preview), 1):
            conn.execute(
                "INSERT INTO leads VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, 2)",
                (i, payload["ALAccountId"], payload["CorrelationId"], start + i,
                 payload["Source"], payload["Category"], payload["Urgency"],
                 json.dumps(payload, sort_keys=True, separators=(",", ":"))),
            )
        conn.executemany(
            """INSERT INTO email_outbox (id, lead_id, created_at, mode, sender, recipient,
                      subject, body, reply_to, status, attempts, accepted_at, provider_id)
               VALUES (?, ?, ?, ?, 'a@example.com', ?, 'Intro', 'Original body',
                       'a@example.com', ?, 1, ?, ?)""",
            [("job-1", 1, start + 1, "smtp", accepted["Email"], "accepted", start + 10, "sent-1"),
             ("job-2", 2, start + 2, "preview", preview["Email"], "preview", None, None)],
        )

    for _ in range(2):
        db.initialize([tenant])
        historical = {lead["id"]: lead for lead in db.list_leads()}
        assert historical.keys() == {1, 2}
        for i, payload in enumerate((accepted, preview), 1):
            lead = historical[i]
            assert lead["payload"] == payload
            assert lead["received_at"] == start + i
            assert lead["duplicate_count"] == 2
            assert lead["original_lead_id"] is None
            assert lead["rebate"] is None
            assert lead["email"]["body"] == "Original body"
            assert lead["email"]["attempts"] == 1
        assert historical[1]["email"]["status"] == "accepted"
        assert historical[1]["email"]["accepted_at"] == start + 10
        assert historical[1]["email"]["provider_id"] == "sent-1"
        assert historical[1]["first_outreach_at"] == start + 10
        assert historical[2]["email"]["status"] == "preview"
        assert historical[2]["email"]["accepted_at"] is None
        assert historical[2]["first_outreach_at"] is None

    # The new submission matches only the field unique to one of those rows.
    request = dict(sample, CorrelationId="new", PhoneNumber=phone, Email=email)
    job, created = db.ingest(request, mode="smtp", sender="a@example.com")
    assert created
    repeat = next(lead for lead in db.list_leads() if lead["id"] == job)
    assert repeat["original_lead_id"] == original_id
    assert repeat["rebate"]["reasons"] == ["duplicate"]
    assert repeat["email"]["status"] == "suppressed"
    assert repeat["first_outreach_at"] is None

    assert db.claim("smtp", time()) is None
    assert db.claim("preview", time()) is None
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("SELECT id FROM email_outbox ORDER BY id").fetchall() == [
            ("job-1",), ("job-2",)
        ]
