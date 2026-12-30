"""SQLite lead intake and durable email jobs. All timestamps are Unix seconds."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

from .mailer import render_intro


class UnknownTenant(Exception):
    """No business is configured for this Angi account."""


class PayloadConflict(Exception):
    """A previously accepted request ID was reused with different data."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id INTEGER PRIMARY KEY,
    angi_account_id TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    reply_to TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id),
    angi_account_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    received_at REAL NOT NULL,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    urgency TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE (angi_account_id, correlation_id)
);
CREATE TABLE IF NOT EXISTS email_outbox (
    id TEXT PRIMARY KEY NOT NULL,
    lead_id INTEGER UNIQUE NOT NULL REFERENCES leads(id),
    created_at REAL NOT NULL,
    mode TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    reply_to TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sending', 'accepted', 'preview', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL,
    lease_until REAL,
    accepted_at REAL,
    provider_id TEXT,
    last_error_code TEXT
);
CREATE INDEX IF NOT EXISTS outbox_due ON email_outbox(mode, status, next_attempt_at);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    @contextmanager
    def _connect(self):
        # A connection belongs to one operation. Never share it across request threads.
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self, tenants: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            # Retain historical rows when a mapping disappears from the configuration.
            conn.execute("UPDATE tenants SET active = 0")
            conn.executemany(
                """INSERT INTO tenants (angi_account_id, name, reply_to)
                   VALUES (:angi_account_id, :name, :reply_to)
                   ON CONFLICT(angi_account_id) DO UPDATE
                   SET name=excluded.name, reply_to=excluded.reply_to, active=1""",
                tenants,
            )

    def tenants(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, angi_account_id, name, reply_to FROM tenants WHERE active=1 ORDER BY id"
            )
            return [dict(row) for row in rows]

    def ingest(self, payload: dict, *, mode: str, sender: str) -> tuple[int, bool]:
        """Atomically accept the lead and its frozen intro. Return (job number, created)."""
        account, correlation = payload["ALAccountId"], payload["CorrelationId"]
        # Canonical key order lets a re-serialized JSON object replay successfully.
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            tenant = conn.execute(
                "SELECT * FROM tenants WHERE angi_account_id=? AND active=1", (account,)
            ).fetchone()
            if tenant is None:
                raise UnknownTenant

            now = time()
            row = conn.execute(
                """INSERT INTO leads (tenant_id, angi_account_id, correlation_id, received_at,
                                       source, category, urgency, payload_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(angi_account_id, correlation_id) DO NOTHING
                   RETURNING id""",
                (tenant["id"], account, correlation, now, payload["Source"],
                 payload["Category"], payload["Urgency"], raw),
            ).fetchone()
            if row is None:
                replay = conn.execute(
                    """UPDATE leads SET duplicate_count=duplicate_count+1
                       WHERE angi_account_id=? AND correlation_id=? AND payload_json=?
                       RETURNING id""",
                    (account, correlation, raw),
                ).fetchone()
                if replay is None:
                    raise PayloadConflict
                return replay["id"], False

            subject, body = render_intro(payload, tenant["name"])
            conn.execute(
                """INSERT INTO email_outbox (id, lead_id, created_at, mode, sender, recipient,
                                             subject, body, reply_to, next_attempt_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid4()), row["id"], now, mode, sender, payload["Email"],
                 subject, body, tenant["reply_to"], now),
            )
            return row["id"], True

    def list_leads(self) -> list[dict]:
        """Local dashboard projection, with the original Angi data and email snapshot."""
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT l.tenant_id, t.name AS tenant_name, l.angi_account_id, l.correlation_id,
                          l.received_at, l.duplicate_count, l.payload_json, e.*
                   FROM leads l JOIN tenants t ON t.id=l.tenant_id
                   JOIN email_outbox e ON e.lead_id=l.id ORDER BY l.id DESC"""
            ).fetchall()
        leads = []
        for row in rows:
            email = dict(row)
            lead = {key: email.pop(key) for key in (
                "tenant_id", "tenant_name", "angi_account_id", "correlation_id",
                "received_at", "duplicate_count",
            )}
            lead["id"] = email["lead_id"]
            lead["payload"] = json.loads(email.pop("payload_json"))
            lead["email"] = email
            leads.append(lead)
        return leads

    def claim(self, mode: str, now: float) -> dict | None:
        """Lease a due job atomically. A crash makes it claimable again after 90s."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            candidate = conn.execute(
                """SELECT id, status FROM email_outbox WHERE mode=:mode AND (
                       (status='pending' AND next_attempt_at<=:now) OR
                       (status='sending' AND lease_until<=:now)
                   ) ORDER BY created_at, rowid LIMIT 1""",
                {"mode": mode, "now": now},
            ).fetchone()
            if candidate is None:
                return None
            row = conn.execute(
                """UPDATE email_outbox SET status='sending', attempts=attempts+1,
                          lease_until=?, next_attempt_at=NULL WHERE id=? RETURNING *""",
                (now + 90, candidate["id"]),
            ).fetchone()
            return {**row, "reclaimed": candidate["status"] == "sending"}

    def finish(
        self, job: dict, *, status: str, now: float, provider_id: str | None = None,
        error: str | None = None, retry_at: float | None = None,
    ) -> bool:
        """A late response from a superseded attempt must never overwrite newer state."""
        if status not in {"accepted", "preview", "failed", "pending"}:
            raise ValueError("Invalid completion status")
        if (status == "pending") != (retry_at is not None):
            raise ValueError("Only pending jobs need a retry time")
        with self._connect() as conn:
            result = conn.execute(
                """UPDATE email_outbox SET status=?, provider_id=?, last_error_code=?,
                          accepted_at=?, next_attempt_at=?, lease_until=NULL
                   WHERE id=? AND attempts=? AND status='sending'""",
                (status, provider_id, error, now if status == "accepted" else None, retry_at,
                 job["id"], job["attempts"]),
            )
            return result.rowcount == 1
