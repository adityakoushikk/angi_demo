"""Exercise the public webhook against an isolated SQLite file, without sending mail."""

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.mailer import MailSettings
from app.main import create_public_app


ROUTE = "/api/leads/angi"
API_KEY = "test-only-angi-webhook-key-0123456789"
AUTH = {"X-API-KEY": API_KEY}


@pytest.fixture
def payload():
    path = Path(__file__).resolve().parents[1] / "fixtures" / "lead.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "demo.db")
    database.initialize([
        {"angi_account_id": "123456", "name": "Sparkle Cleaning", "reply_to": "clean@example.com"},
        {"angi_account_id": "789012", "name": "Denver Plumbing", "reply_to": "pipes@example.com"},
    ])
    return database


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("MAIL_MODE", "preview")
    app = create_public_app(db, API_KEY, MailSettings.from_env(), start_worker=False)
    with TestClient(app) as http:
        yield http


def test_lead_and_email_are_persisted_before_acknowledgment(client, payload, db):
    payload["PostalAddress"].update(AddressSecondLine="", PostalCode="01234")
    payload["FutureField"] = {"source_details": ["phone", "mobile"]}

    response = client.post(ROUTE, headers=AUTH, json=payload)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == "<success>job number 1</success>"
    assert response.headers["X-Lead-Id"] == "1"
    assert response.headers["X-Lead-Duplicate"] == "false"
    lead, = db.list_leads()
    assert lead["tenant_name"] == "Sparkle Cleaning"
    assert lead["payload"] == payload
    assert lead["email"]["status"] == "pending"
    assert lead["email"]["recipient"] == payload["Email"]
    assert lead["email"]["reply_to"] == "clean@example.com"


def test_retry_returns_same_receipt_and_keeps_original_email(client, payload, db):
    first = client.post(ROUTE, headers=AUTH, json=payload)
    assert first.status_code == 200
    original, = db.list_leads()
    # Reordering JSON object keys does not change the request's meaning.
    replay = dict(reversed(payload.items()))
    for _ in range(3):
        retry = client.post(ROUTE, headers=AUTH, json=replay)
        assert retry.status_code == 200
        assert retry.text == first.text
        assert retry.headers["X-Lead-Id"] == first.headers["X-Lead-Id"]
        assert retry.headers["X-Lead-Duplicate"] == "true"

    lead, = db.list_leads()
    assert lead["duplicate_count"] == 3
    assert lead["email"]["id"] == original["email"]["id"]


def test_same_customer_can_request_more_work_or_contact_another_tenant(client, payload, db):
    requests = [
        payload,
        {**payload, "CorrelationId": "dbeac885-8997-4b76-9ea9-4a111d426db1"},
        {**payload, "ALAccountId": "789012"},
    ]
    for index, body in enumerate(requests):
        result = client.post(ROUTE, headers=AUTH, json=body)
        assert result.status_code == 200
        assert result.headers["X-Lead-Duplicate"] == "false"
        expected = "true" if index == 1 else "false"
        assert result.headers["X-Lead-Repeat"] == expected
        assert result.headers["X-Credit-Review"] == expected
    rows = db.list_leads()
    assert len({row["id"] for row in rows}) == 3
    assert len({row["email"]["id"] for row in rows if row["email"]["id"]}) == 2
    assert rows[1]["email"]["status"] == "suppressed"
    assert rows[1]["original_lead_id"] == rows[2]["id"]
    assert sorted(row["tenant_name"] for row in rows) == [
        "Denver Plumbing", "Sparkle Cleaning", "Sparkle Cleaning",
    ]
    plumbing = next(row for row in rows if row["tenant_name"] == "Denver Plumbing")
    assert plumbing["email"]["reply_to"] == "pipes@example.com"


def test_email_matching_keeps_raw_payload_and_strips_recipient(client, payload, db):
    original = dict(payload, Email="  Jamie.Rivera@example.com ")
    assert client.post(ROUTE, headers=AUTH, json=original).status_code == 200
    saved, = db.list_leads()
    assert saved["payload"] == original
    assert saved["email"]["recipient"] == "Jamie.Rivera@example.com"
    repeat = dict(payload, CorrelationId="again", PhoneNumber="2125550111", Email="jamie.rivera@example.com")
    response = client.post(ROUTE, headers=AUTH, json=repeat)
    assert response.headers["X-Lead-Repeat"] == "true"
    assert db.list_leads()[0]["rebate"]["matched_on"] == ["email"]
    invalid = dict(payload, Email="jamie@example.com\r\n")
    assert client.post(ROUTE, headers=AUTH, json=invalid).status_code == 422


def test_reused_id_cannot_redirect_existing_email(client, payload, db):
    assert client.post(ROUTE, headers=AUTH, json=payload).status_code == 200
    changed = {**payload, "Email": "different@example.com"}
    result = client.post(ROUTE, headers=AUTH, json=changed)
    assert result.status_code == 409
    assert "<success>" not in result.text
    lead, = db.list_leads()
    assert lead["payload"] == payload
    assert lead["email"]["recipient"] == payload["Email"]


@pytest.mark.parametrize("headers", [{}, {"X-API-KEY": "wrong-key"}])
def test_missing_or_incorrect_key(client, payload, db, headers):
    result = client.post(ROUTE, headers=headers, json=payload)
    assert result.status_code == 401
    assert payload["Email"] not in result.text
    assert API_KEY not in result.text
    assert db.list_leads() == []


@pytest.mark.parametrize("patch", [
    {"Email": "invalid-email"},
    {"PostalAddress": {"City": "Indianapolis"}},
    {"ALAccountId": "000000"},
    {"ALAccountId": ""},
    {"CorrelationId": ""},
])
def test_invalid_or_unmapped_lead_creates_no_work(client, db, payload, patch):
    body = {**payload, **patch}
    result = client.post(ROUTE, headers=AUTH, json=body)
    assert result.status_code == 422
    assert "<success>" not in result.text
    assert body["Email"] not in result.text
    assert db.list_leads() == []


@pytest.mark.parametrize(("content_type", "body", "expected"), [
    ("text/plain", b"{}", 415),
    ("application/json", b'{"FirstName":', 400),
    ("application/json", b" " * (256 * 1024) + b"{}", 413),
])
def test_wire_errors(client, db, content_type, body, expected):
    result = client.post(ROUTE, headers={**AUTH, "Content-Type": content_type}, content=body)
    assert result.status_code == expected
    assert "<success>" not in result.text
    assert db.list_leads() == []


def test_failed_database_write_does_not_acknowledge(client, db, monkeypatch, payload):
    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("internal database failure")

    monkeypatch.setattr(db, "ingest_receipt", unavailable)
    result = client.post(ROUTE, headers=AUTH, json=payload)
    assert result.status_code == 503
    assert "<success>" not in result.text
    assert "internal database failure" not in result.text
    assert db.list_leads() == []


def test_public_port_does_not_expose_admin_or_docs(client):
    for path in ["/", "/docs", "/redoc", "/openapi.json", "/api/leads", "/api/tenants"]:
        assert client.get(path, headers=AUTH).status_code == 404
