# Angi intake architecture

**Design goal** — Respond to an eligible homeowner quickly, from the correct business, without losing a request or scheduling two introductions when Angi retries. The system accepts a lead only after it saves both the lead and its follow-up email.

Run `./run.sh --demo --tunnel` from this folder on macOS with Python 3.12 and ngrok configured. Open [the local dashboard](http://127.0.0.1:8001) and use `./post.sh --ngrok` in another terminal. Demo mode saves email previews locally. Stop with `./run.sh --stop`.

[Example request](fixtures/lead.json) · [Tenant configuration](fixtures/tenants.json)

## Follow one request

```text
Interviewer acting as Angi
   │  HTTPS POST /api/leads/angi, JSON and X-API-KEY
   ▼
ngrok → FastAPI on 127.0.0.1:8000
   │  Authenticate → validate nested payload → look up ALAccountId
   ▼
SQLite write transaction
   ├─ Unknown account             → 422, no write
   ├─ Same key, different payload → 409, preserve original lead
   ├─ Exact replay                → increment duplicate count, return original 200
   └─ New pair                    → insert lead + pending email together
                                      │
                                    COMMIT
                                      │
          ┌───────────────────────────┴────────────────────┐
          ▼                                                ▼
HTTP 200 with job number                       Background sender claims job
                                               ├─ Preview → local email only
                                               ├─ Resend / SMTP → homeowner
                                               └─ Record result and retry time
                                                            │
                                                            ▼
Local dashboard on 127.0.0.1:8001  ◀───────────────────── SQLite
```

The two paths after commit run independently. A slow provider does not block the HTTP response. A successful provider call means the provider accepted the email. Only the homeowner's mailbox or a delivery event can prove delivery.

## Why this stack

| Choice | Alternative considered | Decision for this prototype |
| --- | --- | --- |
| Python 3.12, FastAPI, Pydantic | TypeScript, Next.js and Zod | Python was already working on this laptop. Pydantic handles the nested contract while Python provides SQLite and SMTP. TypeScript is equally viable for a team with existing Node infrastructure. |
| One process, two localhost listeners | Deploy a public site on Vercel | The brief requires ngrok. Only the webhook is tunneled. The local UI has access to homeowner records and the secret-copy action, so it stays on a separate port. |
| Plain HTML, CSS and browser JavaScript | React and a build system | A small dashboard can use the browser directly. No npm installs, build step, CORS setup or third dev server. A larger shared product UI would benefit from components. |
| SQLite in WAL mode | PostgreSQL | A local file supports atomic writes and uniqueness without service startup. WAL lets readers coexist with a writer. For multiple hosts or sustained concurrent writes, move to PostgreSQL. |
| Transactional outbox and one background task | Inline send, in-memory task, Redis or Celery | Inline delivery ties response time to a provider. A memory-only task disappears on restart. SQLite already persists the job, so a separate queue adds little for this workload. |
| Deterministic email template | LLM-generated outreach | The first message only needs a name, service, timing and tenant. A template is testable and never invents prices or availability. |
| Resend API or authenticated SMTP | One provider hardcoded throughout | Resend supports safe keyed retries. SMTP works with an existing mailbox. Both use the same stored message and produce visible outcomes. Local preview uses neither network transport. |

## Database model

```text
tenants (one) ────────< leads (many) ───────── email_outbox (one per lead)
   id                 tenant_id, id           lead_id UNIQUE, id (UUID)
```

| Table | Data | Invariant |
| --- | --- | --- |
| `tenants` | Internal ID, Angi account ID, name, reply address, active flag | One configured account identifies a business. Retired mappings remain available for historical records. |
| `leads` | Tenant ID, account, correlation ID, source, category, urgency, time, duplicate count and complete JSON | `UNIQUE(angi_account_id, correlation_id)` prevents two records for one delivery. |
| `email_outbox` | Lead ID, frozen sender and content, mode, status, attempts, lease, retry time, acceptance time, provider reference and error code | `UNIQUE(lead_id)` ensures a single introduction job per lead. |

**Example** — Bob's first request on account `123456` maps to Sparkle Cleaning. Account `789012` maps to Denver Plumbing, and `345678` maps to Reliable HVAC. Each new request adds a lead row with its own tenant foreign key. A repeat customer with a new correlation ID can request more work. A different business can receive the same correlation ID independently.

**Assumptions to confirm** — The supplied *Angi JSON Lead Feed* PDF shows both IDs on page 3, but omits them from the required-fields table on page 2. This implementation requires both as nonempty strings. It assumes retries keep both IDs and the same JSON values. A reordering of object properties is harmless. Unit or address line two can be blank or omitted. The original JSON values and extra fields are retained, while key order and whitespace are normalized. One shared API key authenticates the trusted lead source. It does not isolate untrusted tenant clients.

## What happens under failure

| Event | Behavior |
| --- | --- |
| Missing or invalid key | 401 before body processing. No customer data echoed. |
| Invalid JSON, duplicate JSON keys, oversized request or wrong content type | 400, 413 above 256 KiB, or 415. |
| Incomplete lead, invalid email or unknown account | 422. Fix the data or mapping before replaying. No fallback tenant. |
| Angi repeats an accepted request | 200 with the same success text and job number. Increment the duplicate count. Never enqueue another message. |
| Same account and correlation ID, changed payload | 409. Do not silently replace the original recipient. Determine whether the source intended a correction or a new request. |
| Two simultaneous deliveries | A short SQLite transaction and database uniqueness serialize the inserts. The second caller receives the original receipt on an exact replay. |
| Email row cannot be inserted | Roll back the lead as well. A SQLite error means 503, permitting an Angi retry. |
| Network failure before Angi sees the success response | Angi can safely retry. The PDF specifies up to three retries, 15 minutes apart. A 200 without the agreed success marker also triggers a retry. |
| Temporary provider rejection or timeout | Retry eligible failures after 30, 120 and 600 seconds, respecting longer provider retry hints. Stop after four attempts. These are independent of Angi's retry schedule. |
| Crash while sending | A 90-second lease prevents immediate reprocessing. A late result cannot overwrite a newer claim. Resend retries reuse `angi-intro/<outbox UUID>` and the frozen message within the [24-hour window](https://resend.com/docs/dashboard/emails/idempotency-keys). Stale uncertain jobs require review. |
| SMTP disconnect during submission or expired SMTP lease | The server might already have accepted the message. Mark failed for manual review to avoid an automatic second send. SMTP does not guarantee exactly-once delivery. |
| Permanent rejection or attempts exhausted | Preserve the lead and failure code in the outbox. The dashboard shows the failure. Investigate before retrying. |
| Switching providers | Only the active mode's jobs are claimed. Old previews cannot turn into live sends. |

## Code tour

- [app/__main__.py](app/__main__.py) configures secrets, tenant mappings, both listeners and optional ngrok.
- [app/main.py](app/main.py) authenticates the POST and formats the response. [app/schemas.py](app/schemas.py) validates the field names and address.
- [app/db.py](app/db.py) owns the schema, transaction, duplicate handling, job claims and results.
- [app/worker.py](app/worker.py) schedules retries. [app/mailer.py](app/mailer.py) renders a personalized invitation and delivers it.
- [app/dashboard.py](app/dashboard.py) serves the private interface in [app/static](app/static). Test submissions call the real webhook in process. [app/post.py](app/post.py) tests over HTTP.
- [tests](tests) exercises the request contract, transaction rollback, racing requests, replay protection, email transports, restarts and dashboard isolation.

## Analytics and production boundaries

In SQLite, timestamps use UTC Unix seconds. This query counts leads per tenant and measures provider acceptance latency. Preview records have no acceptance timestamp.

```sql
SELECT t.name, count(*) AS leads, sum(l.duplicate_count) AS duplicates,
       sum(e.status = 'failed') AS failures,
       round(avg(e.accepted_at - l.received_at), 2) AS avg_seconds_to_accept
FROM leads AS l
JOIN tenants AS t ON t.id = l.tenant_id
JOIN email_outbox AS e ON e.lead_id = l.id
GROUP BY t.id, t.name;
```

For this interview the dashboard polls all leads for a small, trusted local dataset. A real deployment needs authenticated tenant-scoped views, pagination, retention rules for personal data, key rotation, rate limits, backups and monitoring of failed or aging jobs. Capture bounce and delivery events before reporting a delivery rate. Actual appointment conversion requires a later booking integration.
