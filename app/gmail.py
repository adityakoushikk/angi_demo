"""Configure one local Gmail sender after verifying its login, without sending mail."""
import getpass
import os
import re
import sys
import tempfile
import warnings
from pathlib import Path

from dotenv import set_key
from email_validator import validate_email

from .mailer import DeliveryError, MailSettings, check_smtp


def gmail_settings(address: str, password: str) -> MailSettings:
    """Accept Google's grouped App Password format when pasted from the browser."""
    try:
        address = validate_email(address.strip(), check_deliverability=False,
                                 allow_smtputf8=False).normalized
    except ValueError:
        raise ValueError("Enter the full email address of the Google account.") from None
    password = "".join(password.split())
    if not re.fullmatch(r"[a-zA-Z0-9]{16}", password):
        raise ValueError("Use the 16-character Google App Password from https://myaccount.google.com/apppasswords")
    return MailSettings(mode="smtp", sender=address, smtp_username=address, smtp_password=password,
                        smtp_host="smtp.gmail.com", smtp_port=587, smtp_security="starttls")


def connect_gmail(env: Path, address: str, password: str) -> None:
    settings = gmail_settings(address, password)
    values = {
        "MAIL_MODE": settings.mode,
        "EMAIL_FROM": settings.sender,
        "SMTP_HOST": settings.smtp_host,
        "SMTP_PORT": str(settings.smtp_port),
        "SMTP_SECURITY": settings.smtp_security,
        "SMTP_USERNAME": settings.smtp_username,
        "SMTP_PASSWORD": settings.smtp_password,
    }
    overrides = [key for key, value in values.items() if os.getenv(key, value) != value]
    if overrides:
        raise ValueError("Unset these shell overrides and retry: " + ", ".join(overrides))
    try:
        check_smtp(settings)
    except DeliveryError as exc:
        if exc.code in {"smtp_534", "smtp_535"}:
            detail = "Check the account and generate a new Google App Password with 2-Step Verification."
        elif exc.code == "smtp_network":
            detail = "Check your connection to smtp.gmail.com on port 587."
        else:
            detail = "Verify your Google account settings and network, then retry."
        raise ValueError(f"Gmail login failed ({exc.code}). {detail} Your settings are unchanged.") from None

    # Stage the whole update beside .env. An interrupted write cannot partially enable live mail.
    source = env if env.exists() else env.with_name(".env.example")
    with tempfile.TemporaryDirectory(dir=env.parent, prefix=".env.") as directory:
        staged = Path(directory) / "settings"
        staged.write_bytes(source.read_bytes())
        for field, value in values.items():
            set_key(str(staged), field, value)
        staged.chmod(0o600)
        os.replace(staged, env)


def prompt_gmail(env: Path) -> None:
    if not sys.stdin.isatty():
        raise ValueError("Run ./run.sh --gmail in an interactive terminal to protect the App Password.")
    print("Gmail setup · https://myaccount.google.com/apppasswords")
    print("A verified login saves SMTP settings in your private .env and restarts this app in live mode.")
    print("New leads will send real emails. Existing previews stay local. Press Ctrl+C to cancel.")
    try:
        address = input("Gmail address: ")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("Google App Password (hidden, 16 characters): ")
        connect_gmail(env, address, password)
    except getpass.GetPassWarning:
        raise ValueError("Terminal could not hide the password. Retry from Terminal.") from None
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\nGmail setup cancelled.") from None
    print("Gmail login verified. No test email was sent. Use Test lead to send one to yourself.")
