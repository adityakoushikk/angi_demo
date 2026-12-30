"""Render once on intake, then deliver the saved message on each worker attempt."""

import math
import os
import re
import smtplib
import ssl
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, parsedate_to_datetime

import certifi
import httpx
from email_validator import validate_email


class DeliveryError(Exception):
    """Only expose a safe code to the database, logs and dashboard."""

    def __init__(self, code: str, retryable: bool = False, retry_after: float | None = None):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


def _mailbox(address: str, display: bool = False) -> str:
    if not address.isprintable():
        raise ValueError("Invalid mailbox")
    return validate_email(
        address, allow_display_name=display, check_deliverability=False,
    ).normalized


@dataclass(frozen=True)
class MailSettings:
    mode: str = "preview"
    sender: str = "demo@example.com"
    resend_api_key: str = field(default="", repr=False)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = field(default="", repr=False)
    smtp_password: str = field(default="", repr=False)
    smtp_security: str = "starttls"

    def __post_init__(self):
        if self.mode not in {"preview", "resend", "smtp"}:
            raise ValueError("MAIL_MODE must be preview, resend or smtp")
        try:
            _mailbox(self.sender, display=True)
        except ValueError:
            raise ValueError("Set EMAIL_FROM to a single valid sender address") from None
        if self.mode == "resend" and not re.fullmatch(r"[!-~]+", self.resend_api_key):
            raise ValueError("Set RESEND_API_KEY for Resend")
        if self.mode == "smtp":
            if not (self.smtp_host and self.smtp_username and self.smtp_password.strip()):
                raise ValueError("Set SMTP_HOST, SMTP_USERNAME and SMTP_PASSWORD")
            if self.smtp_security not in {"starttls", "ssl"}:
                raise ValueError("SMTP_SECURITY must be starttls or ssl")
            if not 1 <= self.smtp_port <= 65535:
                raise ValueError("SMTP_PORT is out of range")

    @classmethod
    def from_env(cls):
        mode = os.getenv("MAIL_MODE", "preview").strip().lower()
        sender = os.getenv("EMAIL_FROM", "").strip()
        if mode == "preview":
            return cls(mode=mode, sender=sender or "demo@example.com")
        if mode == "smtp":
            security = os.getenv("SMTP_SECURITY", "starttls").strip().lower()
            try:
                port = int(os.getenv("SMTP_PORT") or (465 if security == "ssl" else 587))
            except ValueError:
                raise ValueError("SMTP_PORT must be a number") from None
            return cls(
                mode=mode, sender=sender, smtp_security=security, smtp_port=port,
                smtp_host=os.getenv("SMTP_HOST", "").strip(),
                smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
                smtp_password=os.getenv("SMTP_PASSWORD", ""),
            )
        return cls(mode=mode, sender=sender, resend_api_key=os.getenv("RESEND_API_KEY", "").strip())


def render_intro(payload: dict, tenant_name: str) -> tuple[str, str]:
    def line(value: str) -> str:
        # Keep user-supplied text on one line. Never quote free-form lead notes.
        return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:100]

    business = line(tenant_name)
    name = line(payload["FirstName"]) or "there"
    category = line(payload["Category"])
    # Angi categories can include the service area, e.g. Indianapolis – House Cleaning.
    city = line(payload.get("PostalAddress", {}).get("City", ""))
    service = category.removeprefix(city + " – ").removeprefix(city + " - ")
    location = f" in {city}" if city and service != category else ""
    if service.istitle():
        service = service.lower()
    urgency = line(payload["Urgency"]).lower()
    timing = f" {urgency}" if urgency in {"today", "tomorrow", "this week", "next week", "this month"} else ""
    return (
        f"Your appointment request with {business}",
        f"Hi {name},\n\nThanks for contacting {business} through Angi! "
        f"We’d be happy to help with your request for {service}{location}.\n\n"
        f"Could you reply with two times that work for you{timing}? "
        "We’ll check our schedule and follow up to confirm your appointment.\n\n"
        f"Thanks,\n{business}",
    )


def send(settings: MailSettings, job: dict) -> str | None:
    """Return the accepted provider or SMTP message ID, or None in preview."""
    if settings.mode == "preview":
        return None
    try:
        recipient = _mailbox(job["recipient"])
        sender = _mailbox(job["sender"], display=True)
        if job.get("reply_to"):
            _mailbox(job["reply_to"], display=True)
        if not job["subject"].isprintable() or not re.fullmatch(r"[\w.-]+", str(job["id"]), re.ASCII):
            raise ValueError("Invalid mail header")
    except ValueError:
        raise DeliveryError("invalid_message") from None
    if settings.mode == "resend":
        return _resend(settings, job)
    return _smtp(settings, job, sender, recipient)


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = (float(value) if value.isdecimal()
                   else parsedate_to_datetime(value).timestamp() - time.time())
        return max(0.0, seconds) if math.isfinite(seconds) else None
    except (ValueError, OverflowError, TypeError, OSError):
        return None


def _resend(settings, job):
    payload = {
        "from": job["sender"], "to": [job["recipient"]],
        "subject": job["subject"], "text": job["body"],
    }
    if job.get("reply_to"):
        payload["reply_to"] = job["reply_to"]
    try:
        response = httpx.post(
            "https://api.resend.com/emails", json=payload, timeout=10,
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Idempotency-Key": f"angi-intro/{job['id']}",
            },
        )
    except httpx.RequestError:
        raise DeliveryError("resend_network", retryable=True) from None
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not response.is_success:
        status = response.status_code
        retryable = status in {408, 429} or status >= 500 or (
            status == 409 and data.get("name") == "concurrent_idempotent_requests"
        )
        raise DeliveryError(f"resend_{status}", retryable, _retry_after(response.headers.get("Retry-After")))
    if not isinstance(data.get("id"), str) or not data["id"]:
        raise DeliveryError("resend_missing_id", retryable=True)
    return data["id"]


def _smtp(settings, job, sender, recipient):
    message = EmailMessage()
    message["From"] = job["sender"]
    message["To"] = recipient
    if job.get("reply_to"):
        message["Reply-To"] = job["reply_to"]
    message["Subject"] = job["subject"]
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = f"<angi-intro-{job['id']}@{sender.rsplit('@', 1)[1]}>"
    message.set_content(job["body"])

    with smtp_session(settings) as client:
        try:
            client.send_message(message, from_addr=sender, to_addrs=[recipient])
        except smtplib.SMTPRecipientsRefused as exc:
            status, _ = exc.recipients[recipient]
            raise DeliveryError(f"smtp_{status}", 400 <= status < 500) from None
        except smtplib.SMTPResponseException:
            raise  # Explicit rejection. The session maps it by status code.
        except OSError:
            # SMTP cannot tell us whether a disconnect after DATA means acceptance.
            raise DeliveryError("smtp_outcome_unknown") from None
        return str(message["Message-ID"])


def check_smtp(settings: MailSettings) -> None:
    """Authenticate, then close without submitting any email."""
    if settings.mode != "smtp":
        raise ValueError("SMTP settings required")
    with smtp_session(settings):
        pass


@contextmanager
def smtp_session(settings: MailSettings):
    client = None
    try:
        context = ssl.create_default_context()
        # Some macOS Python builds ship without default CA roots.
        context.load_verify_locations(cafile=certifi.where())
        if settings.smtp_security == "ssl":
            client = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
            client.starttls(context=context)
        client.login(settings.smtp_username, settings.smtp_password)
        yield client
    except smtplib.SMTPResponseException as exc:
        status = exc.smtp_code
        raise DeliveryError(f"smtp_{status}", 400 <= status < 500) from None
    except (ssl.SSLCertVerificationError, smtplib.SMTPNotSupportedError, UnicodeError):
        raise DeliveryError("smtp_configuration") from None
    except OSError:
        raise DeliveryError("smtp_network", retryable=True) from None
    finally:
        if client is not None:
            # A broken QUIT after acceptance must never trigger a second send.
            with suppress(OSError):
                client.quit()
            with suppress(OSError):
                client.close()
