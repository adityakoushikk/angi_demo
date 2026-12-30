import smtplib
import ssl
from unittest.mock import Mock, patch

import pytest
from dotenv import dotenv_values, load_dotenv
from fastapi.testclient import TestClient

from app import gmail
from app.dashboard import create_dashboard
from app.db import Database
from app.mailer import MailSettings
from app.main import create_public_app

SENDER = "demo.sender@example.com"
TEST_CODE = "abcd efgh ijkl mnop"
BASE = "ANGI_API_KEY=keep-the-webhook-key\nMAIL_MODE=preview\n# Keep this comment\n"


@pytest.fixture
def config(tmp_path, monkeypatch):
    for key in ("SMTP_PASSWORD", "MAIL_MODE", "EMAIL_FROM", "SMTP_HOST", "SMTP_PORT",
                "SMTP_USERNAME", "SMTP_SECURITY", "ANGI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / ".env"
    path.write_text(BASE)
    transport = Mock()
    monkeypatch.setattr(smtplib, "SMTP", transport)
    return path, transport


def test_gmail_verifies_login_before_enabling_live_mail(config, monkeypatch):
    path, transport = config
    client = transport.return_value
    client.login.side_effect = lambda *_: assert_unchanged(path)
    gmail.connect_gmail(path, SENDER, TEST_CODE)
    assert transport.call_args.args == ("smtp.gmail.com", 587)
    tls = client.starttls.call_args.kwargs["context"]
    assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED
    client.login.assert_called_once_with(SENDER, TEST_CODE.replace(" ", ""))
    client.send_message.assert_not_called()
    client.quit.assert_called_once()
    values = dotenv_values(path)
    assert values["ANGI_API_KEY"] == "keep-the-webhook-key"
    assert "# Keep this comment" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    with patch.dict("os.environ"):
        load_dotenv(path, interpolate=False)
        assert MailSettings.from_env() == gmail.gmail_settings(SENDER, TEST_CODE)


def assert_unchanged(path):
    assert path.read_text() == BASE


def test_no_changes_or_password_leak_when_google_rejects(config):
    path, transport = config
    transport.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, TEST_CODE.encode())
    with pytest.raises(ValueError, match="smtp_535") as error:
        gmail.connect_gmail(path, SENDER, TEST_CODE)
    assert TEST_CODE not in str(error.value)
    assert_unchanged(path)
    transport.return_value.send_message.assert_not_called()


@pytest.mark.parametrize("address, secret", [
    ("bad-address",TEST_CODE), (SENDER,""), (SENDER,"incorrect length"),
])
def test_invalid_inputs_fail_before_login(config,address,secret):
    path, transport = config
    with pytest.raises(ValueError):
        gmail.connect_gmail(path,address,secret)
    assert_unchanged(path)
    transport.assert_not_called()


def test_incomplete_save_does_not_replace_preview_settings(config, monkeypatch):
    path, _ = config
    monkeypatch.setattr(gmail, "set_key", Mock(side_effect=OSError()))
    with pytest.raises(OSError):
        gmail.connect_gmail(path,SENDER,TEST_CODE)
    assert_unchanged(path)
    assert list(path.parent.iterdir()) == [path]


def test_dashboard_recognizes_gmail_without_returning_password(tmp_path):
    db = Database(tmp_path/"leads.db")
    db.initialize([])
    settings = gmail.gmail_settings(SENDER, TEST_CODE)
    public = create_public_app(db, "local-key", settings, start_worker=False)
    admin = create_dashboard(db, "local-key", settings, public)
    headers = {"X-Local-Request":"1"}
    with TestClient(admin, base_url="http://127.0.0.1:8001") as client:
        result = client.get("/api/dashboard", headers=headers)
        assert result.json()["gmail"]
        assert result.json()["sender"] == SENDER
        assert settings.smtp_password not in result.text
        res = client.post("/api/simulate",headers={**headers,"X-Confirm-Send":"no"},
                          json=result.json()["fixture"])
        assert res.status_code == 400
        assert db.list_leads() == []
