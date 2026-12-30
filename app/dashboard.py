"""Private loopback dashboard. This app never mounts on the public webhook port."""
import json
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .main import ROUTE, read_json
from .tunnel import public_base

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "app" / "static"
FIXTURE = ROOT / "fixtures" / "lead.json"


def create_dashboard(db, api_key, mail, public, *, sample_ids=()):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # Never allow proxy requests, cross-site forms, or browser reads from another origin.
        origin = request.headers.get("origin")
        if (any(h in request.headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded"))
                or (origin and origin != f"http://{request.headers.get('host')}")
                or (request.url.path.startswith("/api/") and request.headers.get("x-local-request") != "1")):
            return PlainTextResponse("Open the dashboard on localhost.", status_code=403)
        response = await call_next(request)
        response.headers.update({
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        })
        return response

    @app.get("/")
    def index():
        return FileResponse(ASSETS / "index.html")

    @app.get("/api/dashboard")
    def state():
        return {"leads": db.list_leads(), "tenants": db.tenants(), "sample_ids": sample_ids,
                "repeat_window_days": db.duplicate_days,
                "mode": mail.mode, "sender": mail.sender,
                "gmail": mail.mode == "smtp" and mail.smtp_host == "smtp.gmail.com",
                "fixture": json.loads(FIXTURE.read_text())}

    @app.get("/api/key")
    def key():
        return PlainTextResponse(api_key)

    @app.post("/api/reviews/{lead_id}/{action}")
    def review(lead_id: int, action: Literal["reviewed", "open"]):
        if not db.review(lead_id, reviewed=action == "reviewed"):
            raise HTTPException(404, "Review not found.")
        return {"status": action}

    @app.get("/api/tunnel")
    def tunnel():
        base = public_base()
        return {"url": base + ROUTE if base else None}

    @app.post("/api/simulate")
    async def simulate(request: Request):
        if mail.mode != "preview" and request.headers.get("X-Confirm-Send") != "yes":
            raise HTTPException(400, "Confirm live email before submitting.")
        payload = await read_json(request)
        # Execute the real public route in process. The dashboard never needs the key in a form.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=public),
                                     base_url="http://localhost") as client:
            result = await client.post(ROUTE, headers={"X-API-KEY": api_key}, json=payload)
        return Response(result.content, status_code=result.status_code,
                        headers={k: v for k, v in result.headers.items()
                                 if k in {"content-type", "x-lead-id", "x-lead-duplicate",
                                          "x-lead-repeat", "x-credit-review"}})

    app.mount("/static", StaticFiles(directory=ASSETS))
    return app
