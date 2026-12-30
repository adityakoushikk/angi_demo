import argparse
import asyncio
import fcntl
import json
import os
import secrets
import signal
import socket
from contextlib import nullcontext

import uvicorn
from dotenv import load_dotenv, set_key
from email_validator import validate_email

from .dashboard import ROOT, create_dashboard
from .db import Database
from .demo import seed_examples
from .gmail import prompt_gmail
from .mailer import MailSettings
from .main import create_public_app
from .tunnel import public_base


def configure(demo):
    os.umask(0o077)
    env = ROOT / ".env"
    if not env.exists():
        env.write_text((ROOT / ".env.example").read_text())
    load_dotenv(env, interpolate=False)
    key = os.getenv("ANGI_API_KEY")
    if not key:
        key = secrets.token_urlsafe(32)
        set_key(str(env), "ANGI_API_KEY", key)
    if not key.isascii() or not key.isprintable() or len(key) < 16 or key.strip() != key:
        raise ValueError("Set ANGI_API_KEY to at least 16 printable ASCII characters without surrounding whitespace.")
    mail = MailSettings.from_env()
    if demo and mail.mode != "preview":
        raise ValueError("Remove --demo when using a live sender.")
    tenants = json.loads((ROOT / "fixtures/tenants.json").read_text())
    if not tenants or len({t["angi_account_id"] for t in tenants}) != len(tenants):
        raise ValueError("Supply at least one tenant with a unique Angi account ID.")
    for t in tenants:
        zips = t.get("service_zips", [])
        if not isinstance(zips, list) or not all(
            isinstance(z, str) and len(z) == 5 and z.isascii() and z.isdigit() for z in zips
        ):
            raise ValueError("service_zips must be a list of five-digit ZIP strings.")
        t["reply_to"] = t.get("reply_to") or os.getenv("EMAIL_REPLY_TO", "").strip()
        if t["reply_to"]:
            validate_email(t["reply_to"], check_deliverability=False)
    days = os.getenv("REPEAT_WINDOW_DAYS", "45")
    if not days.isdecimal():
        raise ValueError("REPEAT_WINDOW_DAYS must be a positive integer.")
    db = Database(ROOT / "data" / ("demo.sqlite3" if demo else "leads.sqlite3"), duplicate_days=int(days))
    db.initialize(tenants)
    samples = seed_examples(db, mail) if demo else []
    public = create_public_app(db, key, mail)
    dashboard = create_dashboard(db, key, mail, public, sample_ids=samples)
    return public, dashboard, mail.mode, db.path


class LocalServer(uvicorn.Server):
    def capture_signals(self):
        # Main coordinates a single shutdown across both listeners.
        return nullcontext()


async def serve(demo, tunnel):
    sockets = []
    process = None
    try:
        for port in (8000, 8001):
            try:
                sockets.append(socket.create_server(("127.0.0.1", port)))
            except OSError as exc:
                raise ValueError(f"Could not bind port {port}. Stop the existing server and retry. {exc}") from exc
        public, dashboard, mode, path = configure(demo)
        servers = [LocalServer(uvicorn.Config(app, host="127.0.0.1", port=port,
                    access_log=False, proxy_headers=False, log_level="warning", ws="none"))
                   for app, port in [(public, 8000), (dashboard, 8001)]]

        def shutdown():
            for server in servers:
                server.should_exit = True

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, shutdown)
        print("Dashboard   http://127.0.0.1:8001", flush=True)
        print("Webhook     POST http://127.0.0.1:8000/api/leads/angi")
        print("Database   ", path)
        print("Email      ", "local previews only" if mode == "preview" else f"LIVE via {mode}")
        existing = await asyncio.to_thread(public_base) if tunnel else None
        if existing:
            print("Reusing separate ngrok tunnel", existing + "/api/leads/angi", flush=True)
        elif not tunnel:
            print("Tunnel      ngrok http 8000 --inspect=false  (separate terminal)", flush=True)
        print("Stop with Ctrl+C or ./run.sh --stop", flush=True)
        tasks = [asyncio.create_task(server.serve(sockets=[sock]))
                 for server, sock in zip(servers, sockets)]
        if tunnel and not existing:
            try:
                process = await asyncio.create_subprocess_exec(
                    "ngrok", "http", "8000", "--inspect=false", "--log=stdout", "--log-level=warn",
                    start_new_session=True,
                    env={key: value for key, value in os.environ.items()
                         if not key.startswith(("SMTP_", "EMAIL_", "ANGI_", "RESEND_"))},
                )
                for _ in range(20):
                    if process.returncode is not None or servers[0].should_exit:
                        break
                    await asyncio.sleep(0.35)
                    base = await asyncio.to_thread(public_base)
                    if base:
                        print("Public POST", base + "/api/leads/angi", flush=True)
                        break
                else:
                    print("No ngrok URL yet. Check Angi webhook in the local dashboard.", flush=True)
            except FileNotFoundError:
                print("ngrok not found. Running locally only.", flush=True)
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        shutdown()
        await asyncio.gather(*tasks)
    finally:
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:
                process.kill()
                await process.wait()
        for sock in sockets:
            sock.close()


def run(args):
    # A held lock distinguishes this project's server from a stale PID file.
    os.umask(0o077)
    if args.gmail:
        # Verify before touching the running demo. Bad credentials leave it available.
        prompt_gmail(ROOT / ".env")
    directory = ROOT / "data"
    directory.mkdir(exist_ok=True)
    with (directory / "server.pid").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not (args.stop or args.gmail):
                print("Already running at http://127.0.0.1:8001. Use ./run.sh --stop before switching modes.")
                return
            lock.seek(0)
            pid = int(lock.read())
            if pid > 1:
                os.kill(pid, signal.SIGTERM)
                fcntl.flock(lock, fcntl.LOCK_EX)
            print("Stopped the local server.")
            if args.stop:
                return
        if args.stop:
            print("The local server is already stopped.")
            return
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()
        asyncio.run(serve(args.demo, args.tunnel))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the Angi webhook and private lead desk.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--gmail", action="store_true", help="Verify Gmail interactively, save settings and start live delivery.")
    action.add_argument("--demo", action="store_true", help="Use an isolated database of fictional leads in preview mode.")
    parser.add_argument("--tunnel", action="store_true", help="Start ngrok on the webhook port and stop it on exit.")
    action.add_argument("--stop", action="store_true", help="Stop the server running in this project.")
    try:
        run(parser.parse_args())
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
