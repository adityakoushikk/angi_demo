"""SQLite lead intake and durable email jobs. All timestamps are Unix seconds."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import time
from uuid import uuid4

from .mailer import render_intro


class UnknownTenant(Exception):
    """No business is configured for this Angi account."""


class PayloadConflict(Exception):
    """A previously accepted request ID was reused with different data."""


class ClearConflict(Exception):
    """The inbox changed during confirmation or a sender is still working."""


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
CREATE TABLE IF NOT EXISTS rebate_candidates (
    lead_id INTEGER PRIMARY KEY REFERENCES leads(id),
    detected_at REAL NOT NULL,
    window_days INTEGER NOT NULL,
    matched_on TEXT NOT NULL,
    outside_service_zips TEXT NOT NULL,
    reviewed_at REAL
);
"""


def _contact(payload):
    phone = re.sub(r"[^0-9]", "", payload.get("PhoneNumber", ""))
    if len(phone) == 11 and phone.startswith("1"):
        phone = phone[1:]
    return phone, payload["Email"].strip().lower()


def _upgrade(conn):
    """Upgrade existing demo databases in place, without creating historical jobs or reviews."""
    columns = {
        "tenants": {"service_zips": "TEXT NOT NULL DEFAULT '[]'"},
        "leads": {
            "norm_phone": "TEXT", "norm_email": "TEXT",
            "original_lead_id": "INTEGER REFERENCES leads(id)", "first_outreach_at": "REAL",
        },
    }
    for table, definitions in columns.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in definitions.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    # For legacy sends the only known evidence is the provider acceptance timestamp.
    legacy = conn.execute(
        """SELECT l.id, l.payload_json, e.accepted_at FROM leads l
           LEFT JOIN email_outbox e ON e.lead_id=l.id WHERE l.norm_email IS NULL"""
    ).fetchall()
    conn.executemany(
        "UPDATE leads SET norm_phone=?, norm_email=?, first_outreach_at=? WHERE id=?",
        ((*_contact(json.loads(r["payload_json"])), r["accepted_at"], r["id"]) for r in legacy),
    )
    for field in ("norm_phone", "norm_email"):
        conn.execute(f"CREATE INDEX IF NOT EXISTS leads_{field} ON leads(tenant_id, {field}, received_at)")


class Database:
    def __init__(self, path: Path | str, duplicate_days: int = 45):
        self.path = Path(path)
        if duplicate_days < 1:
            raise ValueError("REPEAT_WINDOW_DAYS must be a positive integer.")
        self.duplicate_days = duplicate_days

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
            conn.execute("BEGIN IMMEDIATE")
            _upgrade(conn)
            # Retain historical rows when a mapping disappears from the configuration.
            conn.execute("UPDATE tenants SET active = 0")
            conn.executemany(
                """INSERT INTO tenants (angi_account_id, name, reply_to, service_zips)
                   VALUES (:angi_account_id, :name, :reply_to, :service_zips)
                   ON CONFLICT(angi_account_id) DO UPDATE
                   SET name=excluded.name, reply_to=excluded.reply_to,
                       service_zips=excluded.service_zips, active=1""",
                ({**t, "service_zips": json.dumps(t.get("service_zips", []))} for t in tenants),
            )

    def tenants(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, angi_account_id, name, reply_to, service_zips FROM tenants WHERE active=1 ORDER BY id"
            )
            return [{**row, "service_zips": json.loads(row["service_zips"])} for row in rows]

    def ingest(self, payload: dict, *, mode: str, sender: str) -> tuple[int, bool]:
        lead_id, created, _, _ = self.ingest_receipt(payload, mode=mode, sender=sender)
        return lead_id, created

    def ingest_receipt(self, payload: dict, *, mode: str, sender: str) -> tuple[int, bool, bool, bool]:
        """Store a new request, any review, and at most one email in the same transaction."""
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
            phone, email = _contact(payload)
            row = conn.execute(
                """INSERT INTO leads (tenant_id, angi_account_id, correlation_id, received_at,
                                       source, category, urgency, payload_json, norm_phone, norm_email)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(angi_account_id, correlation_id) DO NOTHING
                   RETURNING id""",
                (tenant["id"], account, correlation, now, payload["Source"],
                 payload["Category"], payload["Urgency"], raw, phone, email),
            ).fetchone()
            if row is None:
                replay = conn.execute(
                    """UPDATE leads SET duplicate_count=duplicate_count+1
                       WHERE angi_account_id=? AND correlation_id=? AND payload_json=?
                       RETURNING id, original_lead_id""",
                    (account, correlation, raw),
                ).fetchone()
                if replay is None:
                    raise PayloadConflict
                review = conn.execute(
                    "SELECT 1 FROM rebate_candidates WHERE lead_id=?", (replay["id"],)
                ).fetchone()
                return replay["id"], False, replay["original_lead_id"] is not None, bool(review)

            # Exact retries returned above. Link a distinct submission to the earliest
            # matching receipt in this business's window, even when requests race.
            prior = conn.execute(
                """SELECT id, norm_phone, norm_email FROM leads
                   WHERE tenant_id=? AND id<>? AND received_at BETWEEN ? AND ?
                     AND ((norm_phone=? AND norm_phone<>'') OR (norm_email=? AND norm_email<>''))
                   ORDER BY received_at, id LIMIT 1""",
                (tenant["id"], row["id"], now - self.duplicate_days * 86400, now, phone, email),
            ).fetchone()
            matches = []
            if prior:
                if phone and phone == prior["norm_phone"]:
                    matches.append("phone")
                if email and email == prior["norm_email"]:
                    matches.append("email")
                conn.execute("UPDATE leads SET original_lead_id=? WHERE id=?", (prior["id"], row["id"]))

            zips = json.loads(tenant["service_zips"])
            postal = payload.get("PostalAddress", {}).get("PostalCode", "").strip().split("-")[0]
            outside = zips if postal and postal not in zips else []
            if prior or outside:
                conn.execute(
                    """INSERT INTO rebate_candidates (lead_id, detected_at, window_days,
                           matched_on, outside_service_zips) VALUES (?, ?, ?, ?, ?)""",
                    (row["id"], now, self.duplicate_days, json.dumps(matches), json.dumps(outside)),
                )
            if prior:
                return row["id"], True, True, True  # Save the repeat without another intro.

            subject, body = render_intro(payload, tenant["name"])
            conn.execute(
                """INSERT INTO email_outbox (id, lead_id, created_at, mode, sender, recipient,
                                             subject, body, reply_to, next_attempt_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid4()), row["id"], now, mode, sender, payload["Email"].strip(),
                 subject, body, tenant["reply_to"], now),
            )
            return row["id"], True, False, bool(outside)

    @staticmethod
    def clear_snapshot(rows) -> str:
        """Identify the newest-first lead set the user actually confirmed."""
        if not rows:
            return ""
        retries = sum(r["duplicate_count"] for r in rows)
        return f"{len(rows)}:{rows[0]['id']}:{rows[0]['received_at']}:{retries}"

    def clear_leads(self, snapshot: str) -> dict:
        """Back up the active database and clear its inbox without replacing the open file."""
        with self._connect() as conn:
            # Serialize intake and sender claims with the snapshot check, backup and deletion.
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id, received_at, duplicate_count FROM leads ORDER BY id DESC"
            ).fetchall()
            if not rows or snapshot != self.clear_snapshot(rows):
                raise ClearConflict("The inbox changed. Close this dialog and check the latest leads.")
            if conn.execute("SELECT 1 FROM email_outbox WHERE status='sending' LIMIT 1").fetchone():
                raise ClearConflict("An email is being processed. Wait for it to finish and try again.")

            backups = self.path.parent / "backups"
            backups.mkdir(mode=0o700, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            path = backups / f"{self.path.stem}-{stamp}-{uuid4().hex[:8]}.sqlite3"
            path.touch(mode=0o600, exist_ok=False)
            try:
                # A separate reader can back up all committed WAL pages under the writer lock.
                with self._connect() as source, closing(sqlite3.connect(path)) as target:
                    source.backup(target)
                    target.execute("PRAGMA journal_mode=DELETE")
                    if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise sqlite3.DatabaseError("Backup verification failed")
            except (OSError, sqlite3.Error):
                path.unlink(missing_ok=True)
                raise
            conn.execute("DELETE FROM rebate_candidates")
            conn.execute("DELETE FROM email_outbox")
            conn.execute("DELETE FROM leads")
            return {"cleared": len(rows), "backup": str(path.relative_to(self.path.parent))}

    def review(self, lead_id: int, reviewed: bool) -> bool:
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE rebate_candidates SET reviewed_at=? WHERE lead_id=?",
                (time() if reviewed else None, lead_id),
            )
            return result.rowcount == 1

    def list_leads(self) -> list[dict]:
        """Local dashboard projection, with the original Angi data and email snapshot."""
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT l.id AS job_number, l.tenant_id, t.name AS tenant_name,
                          l.angi_account_id, l.correlation_id, l.original_lead_id, l.first_outreach_at,
                          l.received_at, l.duplicate_count, l.payload_json, r.detected_at, r.window_days,
                          r.matched_on, r.outside_service_zips, r.reviewed_at, e.*
                   FROM leads l JOIN tenants t ON t.id=l.tenant_id
                   LEFT JOIN rebate_candidates r ON r.lead_id=l.id
                   LEFT JOIN email_outbox e ON e.lead_id=l.id ORDER BY l.id DESC"""
            ).fetchall()
        leads = []
        for row in rows:
            email = dict(row)
            lead = {key: email.pop(key) for key in (
                "tenant_id", "tenant_name", "angi_account_id", "correlation_id",
                "received_at", "duplicate_count", "original_lead_id", "first_outreach_at",
            )}
            lead["id"] = email.pop("job_number")
            lead["payload"] = json.loads(email.pop("payload_json"))
            review = {key: email.pop(key) for key in (
                "detected_at", "window_days", "matched_on", "outside_service_zips", "reviewed_at",
            )}
            lead["rebate"] = None
            if review["detected_at"] is not None:
                review["status"] = "reviewed" if review["reviewed_at"] is not None else "open"
                review["matched_on"] = json.loads(review["matched_on"])
                review["outside_service_zips"] = json.loads(review["outside_service_zips"])
                review["reasons"] = (["duplicate"] if review["matched_on"] else []) + (
                    ["out_of_area"] if review["outside_service_zips"] else [])
                lead["rebate"] = review
            if lead["original_lead_id"] is not None:
                # A display state only. There is no job a worker could send later.
                email.update(status="suppressed", attempts=0, recipient=lead["payload"]["Email"].strip())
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
            if mode != "preview":
                conn.execute(
                    "UPDATE leads SET first_outreach_at=COALESCE(first_outreach_at, ?) WHERE id=?",
                    (now, row["lead_id"]),
                )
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
