# Angi intake architecture

The app routes a request to the right business, records each distinct submission and avoids sending a second introduction to a recent contact. It returns a receipt only after SQLite commits the lead, any review evidence and any email job together.

Run `./run.sh --demo --tunnel` from this folder on macOS with Python 3.12 and ngrok configured. Open [the local dashboard](http://127.0.0.1:8001) and use `./post.sh --ngrok` in another terminal. Demo mode saves email previews locally. Stop with `./run.sh --stop`.

[Setup and testing](README.md) · [Example request](fixtures/lead.json) · [Tenant configuration](fixtures/tenants.json)

## Follow one request

```text
Interviewer acting as Angi
   │  HTTPS POST /api/leads/angi, JSON and X-API-KEY
   ▼
ngrok → FastAPI on 127.0.0.1:8000
   │  Authenticate → validate nested payload
   ▼
SQLite write transaction
   ├─ Unmapped ALAccountId → 422
   ├─ Known account + CorrelationId
   │     ├─ Changed data → 409, preserve original lead
   │     └─ Same data → count retry, return original receipt
   └─ New submission → save lead for this business
         ├─ Recent phone or email match → link prior lead, skip email
         ├─ No contact match → queue one introduction
         └─ Contact match or ZIP outside service area → save review evidence
   │
   ▼
 COMMIT
   ├─ HTTP 200 with job number
   └─ Background sender picks up queued emails
          ├─ Preview → local email only
          ├─ Resend / SMTP → homeowner
          └─ Save outcome and any retry time in SQLite

Local dashboard on 127.0.0.1:8001 reads leads, reviews and email status.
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
tenants  1 ─── many leads
                     ├── optional earlier lead via original_lead_id
                     ├── optional email_outbox job
                     └── optional rebate_candidates review
```

| Table | Data | Invariant |
| --- | --- | --- |
| `tenants` | Internal ID, Angi account ID, name, reply address, active flag and optional service ZIPs | One configured account identifies a business. Retired mappings remain available for historical records. |
| `leads` | Business, correlation ID, original JSON, normalized contact details, receipt time, retry count, optional earlier lead and first outreach time | `UNIQUE(angi_account_id, correlation_id)` keeps retries on the same row. |
| `email_outbox` | Lead ID, frozen sender and content, mode, status, attempts, lease, retry time, acceptance time, provider reference and error code | `UNIQUE(lead_id)` allows at most one introduction per lead. Suppressed leads have no job. |
| `rebate_candidates` | Lead and the evidence that triggered review | Review stays local to the demo. No claim is submitted to Angi. |

For example, Sparkle Cleaning is one business row for account `123456`. Each distinct submission adds a lead row linked to that business. The app never needs to add a column to the business when another homeowner requests service. Denver Plumbing (`789012`) and Reliable HVAC (`345678`) have independent histories.

## What qualifies for review

1. **Check the submission ID first.** Suppose Jamie submits a request on Monday. If Angi resends the same data with the same account and `CorrelationId`, return the same job number and `X-Lead-Duplicate: true`. This is a transport retry. No additional review or email is created.
2. **Check the contact for a new ID.** Jamie submits again on Wednesday under a different ID. The app compares normalized phone numbers and email addresses within the same business. For example, `(317) 555-0142` and `3175550142` match, as do `Jamie@example.com` and `jamie@example.com`. A match on either field in the last 45 days saves a second lead with its own job number, sets `original_lead_id`, flags it in **Credit review** and skips the introduction. The receipt has `X-Lead-Duplicate: false`, `X-Lead-Repeat: true` and `X-Credit-Review: true`.
3. **Check the ZIP separately.** Reliable HVAC has example service ZIPs `87122` and `87111`. A different ZIP triggers review even for a new contact. A ZIP flag alone allows the introduction. When both checks match, a single review records both reasons and the email stays suppressed. Businesses without service ZIPs skip this check.
4. **Review the evidence.** A shared family phone or a new job at the same house can cause a false match. Compare both requests, dates, service descriptions and contact details. For a ZIP flag, confirm the correct service address and business profile. A suppressed lead has no pending email, so a genuine new job may require manual follow-up.

The lookback is a product choice. Set `REPEAT_WINDOW_DAYS=30` in `.env` and restart to change it from 45 days. [Angi’s lead credit guidelines](https://pro.homeadvisor.com/terms/lead-credit-guidelines) describe discretionary credits for cases such as a consumer submitting the same request twice or supplying an incorrect ZIP whose correction falls outside the business profile. They require requests within 30 days of the charge. The local lead receipt time cannot establish the charge date. The demo assumes no fixed fee, guaranteed refund or universal 24-hour outreach requirement.

### What do the email timestamps mean?

`leads.first_outreach_at` records when the worker first claims a live job. It can be set even if the process crashes before contacting the mail provider. Retries preserve that first timestamp. `email_outbox.accepted_at` records provider acceptance. Neither timestamp proves delivery. Preview and suppressed leads record no live outreach.

On upgrade, the app indexes contacts from existing payloads. For old accepted messages the earliest known evidence is the acceptance time, shown as **First evidence**. The upgrade creates no historical reviews and queues no new emails. Earlier previews in the same database count as contacts. Use the separate `--demo` database when rehearsing.

### Assumptions to confirm

The supplied *Angi JSON Lead Feed* PDF shows both IDs on page 3, but omits them from the required-fields table on page 2. This implementation requires both as nonempty strings. It assumes retries keep both IDs and the same JSON values. A reordering of object properties is harmless. Unit or address line two can be blank or omitted. The original JSON values and extra fields are retained, while key order and whitespace are normalized. One shared API key authenticates the trusted lead source. It does not isolate untrusted tenant clients.

## What happens under failure

| Event | Behavior |
| --- | --- |
| Missing or invalid key | 401 before body processing. No customer data echoed. |
| Invalid JSON, duplicate JSON keys, oversized request or wrong content type | 400, 413 above 256 KiB, or 415. |
| Incomplete lead, invalid email or unknown account | 422. Fix the data or mapping before replaying. No fallback tenant. |
| Angi repeats an accepted request | 200 with the same success text and job number. Increment the duplicate count. Never enqueue another message. |
| Same account and correlation ID, changed payload | 409. Do not silently replace the original recipient. Determine whether the source intended a correction or a new request. |
| Two simultaneous deliveries | SQLite serializes writes. An identical retry receives the original receipt. Two new IDs for the same contact and business produce two leads and one introduction. |
| Required email or review row cannot be inserted | Roll back the lead as well. A SQLite error means 503, permitting an Angi retry. |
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

In SQLite, timestamps use UTC Unix seconds. The left join keeps suppressed leads in the totals. The average includes only provider-accepted messages.

```sql
SELECT t.name, count(*) AS leads, sum(l.duplicate_count) AS webhook_retries,
       count(l.original_lead_id) AS repeat_contacts,
       count(CASE WHEN e.status = 'failed' THEN 1 END) AS failures,
       round(avg(e.accepted_at - l.received_at), 2) AS avg_seconds_to_accept
FROM leads AS l
JOIN tenants AS t ON t.id = l.tenant_id
LEFT JOIN email_outbox AS e ON e.lead_id = l.id
GROUP BY t.id, t.name;
```

For this interview the dashboard polls all leads for a small, trusted local dataset. A real deployment needs authenticated tenant-scoped views, pagination, retention rules for personal data, key rotation, rate limits, backups and monitoring of failed or aging jobs. Capture bounce and delivery events before reporting a delivery rate. Actual appointment conversion requires a later booking integration.
