"""Provider contract tests use fakes for every outbound connection."""

import smtplib
from unittest.mock import Mock

import httpx
import pytest

from app.mailer import DeliveryError, MailSettings, render_intro, send


JOB = {
    "id": "d33c8bdf-9bb4-49cf-8c35-e845bc47746c",
    "sender": "Sparkle Cleaning <mail@example.com>",
    "recipient": "bob@example.com",
    "reply_to": "bookings@example.com",
    "subject": "Your appointment",
    "body": "Hi Bob,\nPlease reply with two times that work for you.",
}
RESEND = MailSettings(mode="resend", sender=JOB["sender"], resend_api_key="test-key")


@pytest.fixture(autouse=True)
def providers(monkeypatch):
    for key in ("MAIL_MODE", "EMAIL_FROM", "RESEND_API_KEY", "SMTP_HOST", "SMTP_USERNAME",
                "SMTP_PASSWORD", "SMTP_SECURITY", "SMTP_PORT"):
        monkeypatch.delenv(key, raising=False)
    mock = Mock()
    monkeypatch.setattr(httpx, "post", mock.http)
    monkeypatch.setattr(smtplib, "SMTP", mock.smtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", mock.smtp_ssl)
    return mock


def test_preview_has_no_network_side_effect(providers):
    settings = MailSettings.from_env()
    assert settings.mode == "preview"
    assert send(settings, JOB) is None
    assert providers.mock_calls == []


def test_intro_uses_tenant_and_form_fields_only():
    subject, text = render_intro({
        "FirstName": "Bob\r\n", "Category": "Indianapolis – House Cleaning", "Urgency": "This Week",
        "PostalAddress": {"City": "Indianapolis"},
        "Description": "Arbitrary notes must not appear",
    }, "Sparkle Cleaning")
    assert "Sparkle Cleaning" in subject and "Sparkle Cleaning" in text
    assert "Hi Bob," in text and "house cleaning in Indianapolis" in text and "this week" in text
    assert "reply" in text and "Arbitrary" not in text


@pytest.mark.parametrize("mode, sender, key", [
    ("unconfigured", "", ""),
    ("resend", "demo@example.com", ""),
    ("resend", "", "key"),
    ("resend", "demo@example.com\r\nBcc: bob@example.com", "key"),
    ("smtp", "demo@example.com", ""),
])
def test_invalid_live_config_fails_closed(monkeypatch, mode, sender, key):
    monkeypatch.setenv("MAIL_MODE", mode)
    monkeypatch.setenv("EMAIL_FROM", sender)
    monkeypatch.setenv("RESEND_API_KEY", key)
    with pytest.raises(ValueError):
        MailSettings.from_env()


@pytest.mark.parametrize("field", ["recipient", "sender", "subject", "reply_to"])
def test_one_recipient_only(providers, field):
    with pytest.raises(DeliveryError) as error:
        send(RESEND, {**JOB, field: JOB[field] + "\nBcc: other@example.com"})
    assert not error.value.retryable
    assert providers.mock_calls == []


def test_resend_retries_with_the_same_frozen_email_and_key(providers):
    providers.http.side_effect = [
        httpx.ReadTimeout("ambiguous outcome"),
        httpx.Response(200, json={"id": "provider-id"}),
    ]
    with pytest.raises(DeliveryError) as error:
        send(RESEND, JOB)
    assert error.value.retryable
    assert send(RESEND, JOB) == "provider-id"
    first, second = providers.http.call_args_list
    assert first == second
    assert first.args == ("https://api.resend.com/emails",)
    assert first.kwargs["headers"]["Idempotency-Key"] == f"angi-intro/{JOB['id']}"
    assert first.kwargs["json"] == {
        "from": JOB["sender"], "to": [JOB["recipient"]], "subject": JOB["subject"],
        "text": JOB["body"], "reply_to": JOB["reply_to"],
    }
    assert "test-key" not in repr(RESEND)


@pytest.mark.parametrize("status, error_name, retryable", [
    (403, "authorization_error", False),
    (409, "invalid_idempotent_request", False),
    (409, "concurrent_idempotent_requests", True),
    (429, "rate_limit_exceeded", True),
    (503, "temporary_failure", True),
])
def test_resend_redacts_provider_detail(providers, status, error_name, retryable):
    providers.http.return_value = httpx.Response(
        status, headers={"Retry-After": "45"},
        json={"name": error_name, "message": JOB["recipient"]},
    )
    with pytest.raises(DeliveryError) as error:
        send(RESEND, JOB)
    assert str(error.value) == f"resend_{status}"
    assert error.value.retryable is retryable
    assert error.value.retry_after == 45


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setenv("MAIL_MODE", "smtp")
    monkeypatch.setenv("EMAIL_FROM", JOB["sender"])
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USERNAME", "user")
    monkeypatch.setenv("SMTP_PASSWORD", "test-password")
    return MailSettings.from_env()


@pytest.mark.parametrize("security", ["ssl", "starttls"])
def test_smtp_single_recipient_and_accepted_before_disconnect(smtp, providers, monkeypatch, security):
    monkeypatch.setenv("SMTP_SECURITY", security)
    settings = MailSettings.from_env()
    transport = providers.smtp_ssl if security == "ssl" else providers.smtp
    client = transport.return_value
    client.quit.side_effect = smtplib.SMTPServerDisconnected("lost after send")
    result = send(settings, JOB)
    assert transport.call_args.args == ("smtp.example.com", 465 if security == "ssl" else 587)
    assert client.starttls.called == (security == "starttls")
    client.login.assert_called_once_with("user", "test-password")
    args = client.send_message.call_args
    assert args.kwargs == {"from_addr": "mail@example.com", "to_addrs": [JOB["recipient"]]}
    message = args.args[0]
    assert message["Message-ID"] == result == f"<angi-intro-{JOB['id']}@example.com>"
    assert message["Reply-To"] == JOB["reply_to"]
    assert message.get_content().strip() == JOB["body"]
    assert "test-password" not in repr(settings)


@pytest.mark.parametrize("phase, exception, retryable, code", [
    ("starttls", TimeoutError(), True, "smtp_network"),
    ("login", smtplib.SMTPAuthenticationError(535, b"denied"), False, "smtp_535"),
    ("send_message", smtplib.SMTPDataError(451, b"retry later"), True, "smtp_451"),
    ("send_message", smtplib.SMTPRecipientsRefused({JOB["recipient"]: (550, b"bad address")}),
     False, "smtp_550"),
    ("send_message", smtplib.SMTPServerDisconnected("lost"), False, "smtp_outcome_unknown"),
])
def test_smtp_fails_cautiously(smtp, providers, phase, exception, retryable, code):
    getattr(providers.smtp.return_value, phase).side_effect = exception
    with pytest.raises(DeliveryError) as error:
        send(smtp, JOB)
    assert error.value.retryable is retryable
    assert error.value.code == code
