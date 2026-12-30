"""Exercise one sender iteration at a time against a real, temporary outbox."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from app import mailer
from app.db import Database
from app.worker import process_one


RESEND = mailer.MailSettings(mode="resend", resend_api_key="test-only-key")
SMTP = mailer.MailSettings(
    mode="smtp", smtp_host="smtp.example.com", smtp_username="demo", smtp_password="test-only"
)


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "worker.sqlite3")
    database.initialize([
        {"angi_account_id": "123456", "name": "Sparkle Cleaning", "reply_to": "hi@example.com"}
    ])
    return database


@pytest.fixture
def send(monkeypatch):
    mock = Mock(return_value="provider-id")
    monkeypatch.setattr(mailer, "send", mock)
    return mock


def email(db):
    return db.list_leads()[0]["email"]


def enqueue(db, mail=RESEND):
    path = Path(__file__).resolve().parents[1] / "fixtures" / "lead.json"
    db.ingest(json.loads(path.read_text(encoding="utf-8")), mode=mail.mode, sender=mail.sender)
    return email(db)["created_at"]


def test_preview_never_contacts_a_provider_or_claims_delivery(db):
    preview = mailer.MailSettings()
    now = enqueue(db, preview)
    with patch.object(mailer, "_resend") as resend, patch.object(mailer, "_smtp") as smtp:
        assert process_one(db, preview, clock=lambda: now)
        assert not process_one(db, preview, clock=lambda: now + 1000)
    resend.assert_not_called()
    smtp.assert_not_called()
    row = email(db)
    assert row["status"] == "preview"
    assert row["accepted_at"] is None
    assert row["provider_id"] is None


def test_timeout_then_acceptance_survives_restart(db, send):
    start = enqueue(db)
    send.side_effect = [mailer.DeliveryError("timeout", retryable=True), "receipt"]
    assert process_one(db, RESEND, clock=lambda: start)
    pending = email(db)
    assert pending["status"] == "pending"
    assert pending["last_error_code"] == "timeout"
    assert pending["next_attempt_at"] == start + 30

    restarted = Database(db.path)
    assert not process_one(restarted, RESEND, clock=lambda: start + 29)
    assert process_one(restarted, RESEND, clock=lambda: start + 30)
    assert not process_one(restarted, RESEND, clock=lambda: start + 300)
    accepted = email(restarted)
    assert accepted["status"] == "accepted"
    assert accepted["attempts"] == 2
    assert accepted["provider_id"] == "receipt"
    assert accepted["accepted_at"] == start + 30
    assert accepted["last_error_code"] is None
    assert accepted["next_attempt_at"] is None
    first, second = [call.args[1] for call in send.call_args_list]
    for field in ["id", "sender", "recipient", "subject", "body", "reply_to"]:
        assert first[field] == second[field]


@pytest.mark.parametrize(("retry_after", "expected_wait"), [(5, 30), (180, 180)])
def test_rate_limit_observes_backoff_and_provider_retry_after(db, send, retry_after, expected_wait):
    start = enqueue(db)
    send.side_effect = mailer.DeliveryError("resend_429", retryable=True, retry_after=retry_after)
    assert process_one(db, RESEND, clock=lambda: start)
    assert email(db)["next_attempt_at"] == start + expected_wait
    assert not process_one(db, RESEND, clock=lambda: start + expected_wait - 1)
    send.assert_called_once()


def test_repeated_transient_errors_stop_after_four_attempts(db, send):
    start = enqueue(db)
    send.side_effect = mailer.DeliveryError("resend_503", retryable=True)
    for elapsed in [0, 30, 150, 750]:
        assert process_one(db, RESEND, clock=lambda: start + elapsed)
    row = email(db)
    assert row["status"] == "failed"
    assert row["attempts"] == 4
    assert row["last_error_code"] == "resend_503"
    assert row["next_attempt_at"] is None
    assert not process_one(db, RESEND, clock=lambda: start + 10000)
    assert send.call_count == 4


def test_permanent_failure_stops_immediately(db, send):
    start = enqueue(db)
    send.side_effect = mailer.DeliveryError("resend_403")
    assert process_one(db, RESEND, clock=lambda: start)
    assert email(db)["status"] == "failed"
    assert email(db)["last_error_code"] == "resend_403"
    assert not process_one(db, RESEND, clock=lambda: start + 10000)
    send.assert_called_once()


@pytest.mark.parametrize(("mail", "elapsed", "safe_to_retry"), [
    (SMTP, 90, False),
    (RESEND, 90, True),
    (RESEND, 86399, True),
    (RESEND, 86400, False),
])
def test_interrupted_send_recovery_depends_on_idempotency(db, send, mail, elapsed, safe_to_retry):
    start = enqueue(db, mail)
    interrupted = db.claim(mail.mode, start)
    # Crash with the original claim outstanding. The provider might have accepted it.
    restarted = Database(db.path)
    assert not process_one(restarted, mail, clock=lambda: start + 89)
    assert process_one(restarted, mail, clock=lambda: start + elapsed)
    row = email(restarted)
    if safe_to_retry:
        send.assert_called_once()
        assert send.call_args.args[1]["id"] == interrupted["id"]
        assert row["status"] == "accepted"
    else:
        send.assert_not_called()
        assert row["status"] == "failed"
        assert row["last_error_code"] == "check_provider_before_retry"


def test_unexpected_sender_exception_does_not_log_private_text(db, send, caplog):
    start = enqueue(db)
    send.side_effect = ValueError("private provider response")
    assert process_one(db, RESEND, clock=lambda: start)
    assert email(db)["status"] == "failed"
    assert email(db)["last_error_code"] == "unexpected_sender_error"
    assert "private provider response" not in caplog.text
