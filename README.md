# Angi lead intake

This service routes each Angi lead to a business and stores the request in SQLite. It queues a personalized booking email for a new contact. If the same business recently received a lead with the same phone or email, the app saves the new request for review and skips a second introduction.

**Preview mode is the default.** You can test the complete intake flow without an Angi account or email credentials. No email leaves the machine in preview mode. See the [demo walkthrough](DEMO.md) to practice using **Test lead** and then hand off the curl test.

[Printable demo guide](docs/angi-demo-guide.pdf) · [Design choices and edge cases](DEMO.md#design-choices-and-edge-cases) · [Proposed LLM personalization](DEMO.md#personalization-and-business-impact)

## Choose how to test

- **Testing a running demo?** Get the full HTTPS webhook URL and API key from the host. Skip to [Send your own lead](#send-your-own-lead). You only need curl.
- **Running locally?** Use macOS or Linux with Git, Python 3.12 (`python3` with `venv`), SQLite 3.35+ and curl. The app uses ports 8000 and 8001.

### Local setup

```sh
git clone https://github.com/adityakoushikk/angi_demo.git
cd angi_demo
./run.sh --demo
```

The launcher installs dependencies in `.venv`, creates a private API key in `.env` and seeds nine fictional leads in `data/demo.sqlite3`. Keep this terminal running.

Open the [lead inbox](http://127.0.0.1:8001). Select **Test lead** to submit a request from the UI, or open **Angi webhook** and select **Copy API key** for the curl example. The webhook listens on port 8000. The dashboard stays on port 8001.

For a separate database without samples, use `./run.sh` instead. Stop with Ctrl+C or `./run.sh --stop` before switching modes. Both databases persist across restarts.

**Reset between demos** from **Lead inbox → Clear leads → Back up and clear**. This local action saves a SQLite copy in `data/backups/` and clears every tenant’s leads in the active database, including hidden records, outbox jobs and credit reviews. It cancels pending jobs and waits for you to retry if a send is in progress or a lead arrives during confirmation. Job numbers restart at 1. Replaying an old request can send live mail again. Tenant mappings and credentials stay intact. Keep the backups private because they contain lead data. Restarting an empty `--demo` database restores the nine examples.

## Send your own lead

**Fastest path during a demo** — The host can use [Angi webhook](http://127.0.0.1:8001/#webhook) to choose a business and **New example**, then share **Copy curl** and privately send **Copy API key**. Paste the command into Bash or Zsh. It prompts for the key, and for a consenting recipient if the host left the email blank. **Copy JSON** provides the body for a custom client. Replace the placeholder address before sending live mail.

### Standalone curl

In a second Bash or Zsh terminal, use the local URL below or replace it with the **full URL** from the demo host, including `/api/leads/angi`. Paste the API key when the terminal waits for input and press Enter. The key stays hidden.

```sh
WEBHOOK_URL='http://127.0.0.1:8000/api/leads/angi'
read -rs ANGI_API_KEY
```

The request below uses fictional data for **preview mode**. In **live mode**, replace `Email` with an approved inbox before sending. The sender comes from the host’s configuration. The recipient comes from the JSON.

Keep phone numbers, postal codes and both IDs as JSON strings. To test a fresh introduction on a database that already has leads, use a new `CorrelationId`, a phone number **and** an email address unused recently by this business. Matching either contact field suppresses the introduction.

```sh
printf 'X-API-KEY: %s\n' "$ANGI_API_KEY" | curl -sS -i -X POST "$WEBHOOK_URL" \
  -H @- \
  -H 'Content-Type: application/json' \
  --data-binary '{
    "FirstName": "Jamie",
    "LastName": "Rivera",
    "PhoneNumber": "3175550142",
    "PostalAddress": {
      "AddressFirstLine": "123 Maple St",
      "AddressSecondLine": "",
      "City": "Indianapolis",
      "State": "IN",
      "PostalCode": "46203"
    },
    "Email": "jamie.rivera@example.com",
    "Source": "Angi Quote Request",
    "Description": "I would like a quote for recurring house cleaning.",
    "Category": "Indianapolis – House Cleaning",
    "Urgency": "This Week",
    "CorrelationId": "8ae11876-3319-4dc5-ad8f-c1a64ec170ba",
    "ALAccountId": "123456"
  }'
```

On a fresh demo database with nine samples, the first request returns a receipt like this.

```http
HTTP/1.1 200 OK
X-Lead-Id: 10
X-Lead-Duplicate: false
X-Lead-Repeat: false
X-Credit-Review: false

<success>job number 10</success>
```

HTTP 200 means the app saved the request or recognized a retry. Mail delivery happens separately. Search for **Jamie Rivera** in the dashboard. **Lead details** shows Sparkle Cleaning, **Raw JSON** shows the request, and **Email** shows the invitation to suggest two appointment times.

### Verify routing, retries and credit review

Run this table in **preview mode** to avoid sending live email when switching businesses. Submit the original example once, then start each test from that example. Use a distinct new ID for each row that calls for one.

| Change to the example | Expected result |
| --- | --- |
| Send the same request again | 200, same job number, `X-Lead-Duplicate: true`. No extra lead or email. |
| Change only `Email` while keeping both IDs | 409. The original lead and recipient stay unchanged. |
| Use a new `CorrelationId`, `"(317) 555-0142"` and `"another@example.com"` | 200, new job number, `X-Lead-Duplicate: false`, `X-Lead-Repeat: true` and `X-Credit-Review: true`. Only the phone matches. No second email. |
| Use a new ID, `"3175550144"` and `"Jamie.Rivera@example.com"` | 200, new lead. Only the email matches. Review flagged and introduction skipped. |
| Use a new ID, `"3175550143"` and `"jamie.second@example.com"` | 200, new lead and a new email preview. |
| Change only `ALAccountId` to `"789012"` | 200, separate lead and introduction for Denver Plumbing. |
| Change only `ALAccountId` to `"345678"` | 200, Reliable HVAC. ZIP `46203` triggers review. A ZIP flag alone still queues an email. |
| Set `ALAccountId` to `"999999"` | 422, no matching business and no saved lead. |
| Omit the API key or use an incorrect key | 401, no lead saved. |

`ALAccountId` selects the [configured business](fixtures/tenants.json). `CorrelationId` identifies one submission to that account. The job number is the app’s own ID for the stored lead. **Credit review** shows why a lead was flagged and links a repeat to the earlier lead.

The demo checks the previous **45 days** of leads per business. Set `REPEAT_WINDOW_DAYS=30` in `.env` and restart to try a shorter window. Reliable HVAC covers `87122` and `87111` in this example. Businesses without configured ZIPs skip that check.

These are local review rules. The app never requests or promises a credit. [Angi’s published guidelines](https://pro.homeadvisor.com/terms/lead-credit-guidelines) describe discretionary credits and a separate 30-day deadline from the charge. See [how review works](SYSTEM_DESIGN.md#what-qualifies-for-review) for the evidence a person should check.

In preview mode, `./post.sh` sends [the fixture](fixtures/lead.json) with the local key. Run it twice to exercise retries, then run `./post.sh --new` to submit the same contact under a new ID. Use `./post.sh --file path/to/lead.json` for your own file.

## Host a remote test with ngrok

With an authenticated [ngrok CLI](https://ngrok.com/docs/getting-started), start the demo using `./run.sh --demo --tunnel`. On the dashboard, open **Angi webhook** and confirm **Public ngrok endpoint** appears. Share **Copy URL** and **Copy API key** privately with the tester. The tester can use the curl example above without cloning this repository.

Only tunnel port 8000. Port 8001 exposes local contact data and configuration. To verify the public route from the host, run `./post.sh --ngrok`. Stop the app and its tunnel with `./run.sh --stop`.

## Optional live email

### Gmail setup

1. With [2-Step Verification enabled](https://support.google.com/accounts/answer/185833), create a [Google App Password](https://myaccount.google.com/apppasswords) for the sending account. Some managed accounts restrict this option.
2. Run the command below from the project directory in a private terminal. Enter the full Gmail address, then paste the 16-character App Password at the hidden prompt. Spaces between groups are fine. Keep your normal Google password out of this setup.
3. The launcher verifies the login over [Gmail STARTTLS on port 587](https://developers.google.com/workspace/gmail/imap/imap-smtp). A failed login leaves the current configuration and running demo unchanged. A successful login saves the sender and App Password as plaintext in the owner-only, Git-ignored `.env`, preserves the webhook key and restarts the service in live mode. Setup itself sends no test message.

```sh
./run.sh --gmail --tunnel
```

**Check delivery.** Refresh [the dashboard](http://127.0.0.1:8001). Confirm **Live · Gmail** in the sidebar. The live inbox uses `data/leads.sqlite3`, separate from the nine sample leads. Select **Test lead** and use your own approved inbox. For an introduction, choose a business that has not received that email or phone recently. Submit, confirm and check the recipient inbox. A second submission with the same contact details for that business will skip the email, even with a new ID.

**Restart** with `./run.sh --tunnel` to reuse the saved Gmail configuration. The launcher reuses an existing local tunnel to port 8000 if one is available. A separately started ngrok process must be stopped separately.

**Practice without sending** by stopping the server, then running `MAIL_MODE=preview ./run.sh --demo`. This leaves the saved Gmail settings intact. In live Gmail mode **Test lead** suggests a unique [plus address](https://support.google.com/a/users/answer/9282734) for the sender’s inbox and an unused fictional phone. **Repeat lead** reuses the contact with a fresh submission ID.

**Return to preview** with `./run.sh --stop`, then set `MAIL_MODE=preview` in `.env`, clear `SMTP_PASSWORD` and run `./run.sh --demo`. Revoke the App Password in Google when finished. Never share `.env` or the App Password with a tester.

### Other providers

Stop the service, keep the generated key, and edit the ignored `.env` file using [the example settings](.env.example). Use an authorized sender and a recipient who has agreed to receive the test.

| Provider | Settings |
| --- | --- |
| Resend | `MAIL_MODE=resend`, `EMAIL_FROM`, `RESEND_API_KEY` |
| SMTP | `MAIL_MODE=smtp`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY=starttls`, `SMTP_PORT=587` |

Start with `./run.sh` or `./run.sh --tunnel` without `--demo`. Use a fresh correlation ID, approved email address and phone number for the business. Existing previews stay local. **Accepted** means the provider accepted the message. Verify delivery in the recipient's inbox.

## Tests and architecture

After setup, run `.venv/bin/python -m pytest -q` from the repository root. The tests use temporary databases and mocked mail providers. [System design](SYSTEM_DESIGN.md) covers the transaction, duplicate prevention, retry policy and production tradeoffs.
