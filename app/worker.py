"""One email sender per application. The durable queue lives in SQLite."""
import asyncio
import logging
import time

from . import mailer

logger = logging.getLogger(__name__)
BACKOFF = (30, 120, 600)


def process_one(db, mail, *, clock=time.time):
    now = clock()
    job = db.claim(mail.mode, now)
    if job is None:
        return False

    # A prior worker can die between the remote send and the local commit.
    # SMTP has no durable idempotency key, unlike Resend within its retention window.
    if (job.get("reclaimed") and mail.mode == "smtp") or (
        mail.mode == "resend" and job["attempts"] > 1 and now - job["created_at"] >= 86400
    ):
        db.finish(job, status="failed", now=now, error="check_provider_before_retry")
        return True
    if job["attempts"] > len(BACKOFF) + 1:
        db.finish(job, status="failed", now=now, error="attempt_limit")
        return True
    try:
        receipt = mailer.send(mail, job)
    except mailer.DeliveryError as exc:
        now = clock()
        if exc.retryable and job["attempts"] <= len(BACKOFF):
            delay = max(BACKOFF[job["attempts"] - 1], exc.retry_after or 0)
            db.finish(job, status="pending", now=now, error=exc.code, retry_at=now + delay)
        else:
            db.finish(job, status="failed", now=now, error=exc.code)
    except Exception:
        logger.error("Unexpected sender failure for job %s. Check provider before retry.", job["id"])
        db.finish(job, status="failed", now=clock(), error="unexpected_sender_error")
    else:
        status = "preview" if mail.mode == "preview" else "accepted"
        db.finish(job, status=status, now=clock(), provider_id=receipt)
    return True


async def run_sender(db, mail, stop: asyncio.Event):
    while not stop.is_set():
        try:
            if await asyncio.to_thread(process_one, db, mail):
                continue
        except Exception as exc:
            # Never log the provider response, message body or contact details.
            logger.error("Outbox unavailable (%s). Retrying.", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=0.5)
        except TimeoutError:
            pass
