"""The entire public surface of the application is the Angi POST endpoint."""
import asyncio
import json
import secrets
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

from .db import Database, PayloadConflict, UnknownTenant
from .mailer import MailSettings
from .schemas import AngiLead
from .worker import run_sender

ROUTE = "/api/leads/angi"
MAX_BODY = 256 * 1024


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return obj


async def read_json(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send Content-Type application/json.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY:
            raise HTTPException(413, "Payload exceeds 256 KiB.")
        data.extend(chunk)
    try:
        payload = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
        # Reject invalid floating-point constants and unpaired Unicode surrogates, even in extras.
        json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        return payload
    except (ValueError, RecursionError):
        raise HTTPException(400, "Send valid UTF-8 JSON with unique field names.") from None


def create_public_app(db: Database, api_key: str, mail: MailSettings, *, start_worker=True):
    if not api_key:
        raise ValueError("Missing ANGI_API_KEY")

    @asynccontextmanager
    async def lifespan(app):
        stop = asyncio.Event()
        task = asyncio.create_task(run_sender(db, mail, stop)) if start_worker else None
        try:
            yield
        finally:
            stop.set()
            if task:
                await task

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan,
                  redirect_slashes=False)

    @app.post(ROUTE)
    async def receive(request: Request):
        keys = request.headers.getlist("x-api-key")
        if len(keys) != 1 or not secrets.compare_digest(keys[0].encode(), api_key.encode()):
            raise HTTPException(401, "Invalid or missing X-API-KEY.")
        payload = await read_json(request)
        try:
            AngiLead.model_validate(payload)
        except ValidationError as exc:
            fields = [".".join(map(str, err["loc"])) or "body" for err in exc.errors(include_input=False)]
            raise HTTPException(422, "Check these fields: " + ", ".join(fields)) from None

        try:
            lead_id, created = await asyncio.to_thread(
                db.ingest, payload, mode=mail.mode, sender=mail.sender,
            )
            repeat, review = await asyncio.to_thread(db.credit_flags, lead_id)
        except UnknownTenant:
            raise HTTPException(422, "Unknown ALAccountId. Check the tenant mapping.") from None
        except PayloadConflict:
            raise HTTPException(409, "This account and CorrelationId already have a different payload.") from None
        except sqlite3.Error:
            raise HTTPException(503, "Could not save the lead. Retry later.") from None

        return PlainTextResponse(
            f"<success>job number {lead_id}</success>",
            headers={"X-Lead-Id": str(lead_id), "X-Lead-Duplicate": str(not created).lower(),
                     "X-Lead-Repeat": str(repeat).lower(), "X-Credit-Review": str(review).lower()},
        )

    return app
