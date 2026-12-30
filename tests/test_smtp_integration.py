"""Send one webhook through the real worker to an isolated STARTTLS listener."""

import base64
import json
import shutil
import socket
import ssl
import subprocess
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.mailer import MailSettings
from app.main import ROUTE, create_public_app


def receive_message(listener, context):
    """Accept one local SMTP conversation. Require encryption before advertising AUTH."""
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(5)
        with conn.makefile("rb") as stream:
            conn.sendall(b"220 localhost ESMTP\r\n")
            assert stream.readline().lower().startswith(b"ehlo ")
            conn.sendall(b"250-localhost\r\n250 STARTTLS\r\n")
            assert stream.readline().strip().upper() == b"STARTTLS"
            conn.sendall(b"220 Ready for TLS\r\n")

        with context.wrap_socket(conn, server_side=True) as tls, tls.makefile("rb") as stream:
            assert stream.readline().lower().startswith(b"ehlo ")
            tls.sendall(b"250-localhost\r\n250 AUTH PLAIN\r\n")
            method, credentials = stream.readline().strip().rsplit(b" ", 1)
            assert method.upper() == b"AUTH PLAIN"
            assert base64.b64decode(credentials) == b"\0sender@example.com\0test-only"
            tls.sendall(b"235 OK\r\n")
            assert stream.readline().lower().strip() == b"mail from:<sender@example.com>"
            tls.sendall(b"250 OK\r\n")
            assert stream.readline().lower().strip() == b"rcpt to:<bob.builder@example.com>"
            tls.sendall(b"250 OK\r\n")
            assert stream.readline().strip().upper() == b"DATA"
            tls.sendall(b"354 Send message\r\n")
            lines = []
            for line in stream:
                if line == b".\r\n":
                    break
                lines.append(line[1:] if line.startswith(b"..") else line)
            else:
                pytest.fail("Incomplete SMTP message")
            tls.sendall(b"250 Accepted\r\n")
            assert stream.readline().strip().upper() == b"QUIT"
            tls.sendall(b"221 Bye\r\n")
            return BytesParser(policy=policy.default).parsebytes(b"".join(lines))


@pytest.mark.skipif(not shutil.which("openssl"), reason="Temporary SMTP certificate requires openssl")
def test_webhook_to_local_starttls_inbox(tmp_path, monkeypatch):
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    config = tmp_path / "openssl.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3\n[dn]\n[v3]\n"
        "subjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign\n"
        "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
    )
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-config", config, "-subj", "/CN=localhost", "-keyout", key, "-out", cert,
    ], capture_output=True, check=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setattr(socket, "getfqdn", lambda: "client.example.com")

    db = Database(tmp_path / "integration.sqlite3")
    db.initialize([{"name": "Sparkle Cleaning", "angi_account_id": "123456",
                    "reply_to": "bookings@example.com"}])
    payload = json.loads((Path(__file__).parents[1] / "fixtures/lead.json").read_text())
    with socket.create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(1) as pool:
        listener.settimeout(6)
        mail = MailSettings(mode="smtp", sender="sender@example.com", smtp_host="127.0.0.1",
                            smtp_port=listener.getsockname()[1], smtp_security="starttls",
                            smtp_username="sender@example.com", smtp_password="test-only")
        inbox = pool.submit(receive_message, listener, context)
        with TestClient(create_public_app(db, "test-key", mail)) as client:
            for duplicate in ["false", "true"]:
                response = client.post(ROUTE, headers={"X-API-KEY": "test-key"}, json=payload)
                assert response.status_code == 200
                assert response.headers["X-Lead-Duplicate"] == duplicate
            message = inbox.result(timeout=8)

    lead, = db.list_leads()
    job = lead["email"]
    assert lead["duplicate_count"] == 1
    assert (job["status"], job["attempts"]) == ("accepted", 1)
    assert message["Message-ID"] == job["provider_id"]
    assert message["From"] == "sender@example.com"
    assert message["To"] == payload["Email"]
    assert message["Reply-To"] == "bookings@example.com"
    assert "Sparkle Cleaning" in message["Subject"]
    assert "Hi Bob" in message.get_content()
