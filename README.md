# Angi lead intake

This service receives an Angi lead, identifies the business that should follow up, and saves the request and a personalized booking email in SQLite. The local dashboard shows the original JSON, the selected business and the email.

**Preview mode is the default.** You can test the complete intake flow without an Angi account or email credentials. No email leaves the machine in preview mode.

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

## Send your own lead

In a second Bash or Zsh terminal, use the local URL below or replace it with the **full URL** from the demo host, including `/api/leads/angi`. Paste the API key when the terminal waits for input and press Enter. The key stays hidden.

```sh
WEBHOOK_URL='http://127.0.0.1:8000/api/leads/angi'
read -rs ANGI_API_KEY
```

Run the following request as written or change the sample fields. Use fictional contact information in preview mode. Keep phone numbers, postal codes and both IDs as JSON strings.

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

The first request returns HTTP 200 with a generated job number. For example, a new demo database with nine sample leads returns the following receipt.

```http
HTTP/1.1 200 OK
X-Lead-Id: 10
X-Lead-Duplicate: false

<success>job number 10</success>
```

A 200 confirms that the lead and its email job were saved. In the dashboard, search for **Jamie Rivera** and open the lead. **Lead details** shows Sparkle Cleaning, **Raw JSON** shows the request, and **Email** shows the invitation to suggest two appointment times.

### Verify routing and retries

| Change to the example | Expected result |
| --- | --- |
| Run the identical curl command again | 200, same job number, `X-Lead-Duplicate: true`, one email job |
| Change only `Email` while keeping both IDs | 409, original recipient preserved |
| Supply a new `CorrelationId` | 200, new lead even for a returning homeowner |
| Change only `ALAccountId` to `"789012"` | 200, separate lead for Denver Plumbing |
| Set `ALAccountId` to `"999999"` | 422, no matching business and no email job |
| Omit the API key or use an incorrect key | 401, no lead saved |

The [tenant mappings](fixtures/tenants.json) also include `"345678"` for Reliable HVAC. Each account has its own set of correlation IDs. Use a fresh ID when editing a previously submitted request to represent a new lead.

From the repository root, `./post.sh` submits [the supplied fixture](fixtures/lead.json) with the local key. Use `./post.sh --new` for a fresh ID or `./post.sh --file path/to/lead.json` for your own file.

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

**Check delivery.** Refresh [the dashboard](http://127.0.0.1:8001). Confirm **Live · Gmail** in the sidebar. The live inbox uses `data/leads.sqlite3`, separate from the nine sample leads. Select **Test lead**, verify your own address is the recipient, submit and confirm. Look for the booking invitation in your Gmail inbox. A new authenticated webhook sends to its `Email` address automatically, so use only approved addresses for live tests.

**Restart** with `./run.sh --tunnel` to reuse the saved Gmail configuration. The launcher reuses an existing local tunnel to port 8000 if one is available. A separately started ngrok process must be stopped separately.

**Return to preview** with `./run.sh --stop`, then set `MAIL_MODE=preview` in `.env`, clear `SMTP_PASSWORD` and run `./run.sh --demo`. Revoke the App Password in Google when finished. Never share `.env` or the App Password with a tester.

### Other providers

Stop the service, keep the generated key, and edit the ignored `.env` file using [the example settings](.env.example). Use an authorized sender and a recipient who has agreed to receive the test.

| Provider | Settings |
| --- | --- |
| Resend | `MAIL_MODE=resend`, `EMAIL_FROM`, `RESEND_API_KEY` |
| SMTP | `MAIL_MODE=smtp`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_SECURITY=starttls`, `SMTP_PORT=587` |

Start with `./run.sh` or `./run.sh --tunnel` without `--demo`. Submit a new correlation ID with the approved email address. Existing previews stay local. **Accepted** means the provider accepted the message. Verify delivery in the recipient's inbox.

## Tests and architecture

After setup, run `.venv/bin/python -m pytest -q` from the repository root. The tests use temporary databases and mocked mail providers. [System design](SYSTEM_DESIGN.md) covers the transaction, duplicate prevention, retry policy and production tradeoffs.
