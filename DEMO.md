# Angi lead demo

[Printable guide](docs/angi-demo-guide.pdf) · [Setup](README.md#local-setup) · [System design](SYSTEM_DESIGN.md)

## A seven-minute walkthrough

> Jamie moves out Friday and needs a cleaner Thursday. I’ll show how Sparkle Cleaning gets her request, how she gets a reply and what happens if the lead arrives twice.

### Before sharing your screen

- **Practice** with `MAIL_MODE=preview ./run.sh --demo --tunnel`. Emails stay local.
- **Go live** after [Gmail setup](README.md#gmail-setup). Stop the old run with `./run.sh --stop`, then start `./run.sh --tunnel`. Check the [dashboard](http://127.0.0.1:8001) for **Live · Gmail** and **Public ngrok endpoint**.
- **Optional reset** — **Lead inbox → Clear leads → Back up and clear** saves a backup, clears all tenants’ histories in this database and cancels pending emails. Old requests can send again.

### Show the first email · 2 minutes

1. Open **Tenants**. Account `123456` routes to Sparkle Cleaning.
2. Choose **Lead inbox → Test lead**. Keep Jamie’s details. The Gmail `+tag` reaches your inbox.
3. Enter “I’m moving out Friday. Can you clean the house Thursday?” in **Customer notes** and submit.
4. Show **Raw JSON → Lead details → Email**. HTTP 200 confirms intake. **Accepted** means the provider accepted the email. Check Gmail to verify delivery.

### Test the business rules · 3 minutes

| Action | What to show |
| --- | --- |
| **Replay request** | Same request, same job number. Only the retry count changes. |
| **Repeat lead** → submit | New ID, same contact. Show **Suppressed** and compare both submissions in **Credit review**. |
| **Repeat lead** → Denver Plumbing | Keep Jamie’s contact. Denver sends its own introduction. |
| **Test lead** → Reliable HVAC | Out-of-area ZIP `46203` triggers review and allows the email. |

### Hand off to the interviewer · 2 minutes

1. Open **Angi webhook → New example**. Leave **Recipient** blank in live mode. Use **Copy curl** to share the command and **Copy API key** to share the key privately.
2. The interviewer pastes the command into Bash or Zsh, enters the webhook key and supplies an approved email when prompted.
3. Match the job number to the dashboard. [Run the same request](README.md#send-your-own-lead) for a retry. **New ID only** tests a repeat.

## Design choices and edge cases

> I save the lead and email task together before replying to Angi. Gmail can be slow without delaying the receipt. If the app restarts, pending emails are still there.

### Why this stack?

| Choice | Reason |
| --- | --- |
| **FastAPI + Pydantic** | Validate nested JSON and identify missing fields. |
| **SQLite** | Save both records together. Enforce unique IDs per account. |
| **Plain JavaScript** | Run the dashboard without a separate React build. |
| **ngrok** | Expose port `8000`. Keep the dashboard private on `8001`. |
| **SQLite email queue** | Recover pending work after a crash. |
| **Template** | Personalize the first reply quickly at a predictable cost. |

### What can go wrong?

| Situation | Result |
| --- | --- |
| Wrong key or malformed JSON | **401** for the key. **400** for broken JSON. |
| Invalid lead or unknown account | **422**. Check required fields, email and account ID. |
| Identical requests arrive together | **200**. One job number and at most one email. |
| Same account and ID, changed data | **409**. Preserve the original. |
| Database write fails | **503**. Undo the partial write so Angi can retry. |
| Email fails | Retry temporary errors with increasing delays. Flag permanent failures and uncertain sends for review. |

### What I’d change in production

- **Intake.** Set up a permanent HTTPS endpoint, real account mappings and rotating credentials.
- **Scale.** Move to managed PostgreSQL when multiple servers need to write at once. Add backups, tenant access controls and separate email workers.
- **Email.** Use verified business domains and a provider that reports delivery, bounces and replies.
- **Booking.** Check the calendar, confirm a slot and save the booking ID. Escalate exceptions to staff.

## Personalization and business impact

### How could a large language model (LLM) help?

**Today’s template** uses the name, business, service and urgency. It misses Thursday in Jamie’s notes.

> Could you reply with two times that work for you this week?

**Proposed LLM draft** uses the move-out deadline and asks for the missing detail.

> Hi Jamie, thanks for contacting Sparkle Cleaning. With your move on Friday, what time on Thursday would work best for cleaning? We’ll check our schedule and get back to you.

- **Limit the model to wording.** Redact contact details. The app controls recipients, prices and slots.
- **Draft in the background.** If the model is slow or promises an unverified slot, use the template. Save the final text for retries.

### Increase bookings

Aim to contact leads within a minute. Offer two verified slots. Stop follow-ups on reply, booking or opt-out. Randomly test the template against the LLM draft and compare bookings, speed and cost.

### Measure results

Link each booking to one lead. Store source, service, contact times, job outcome, cost, credits and revenue. Compare weekly results by business. Exclude webhook retries.

| Metric | Calculation |
| --- | --- |
| Booking rate | Share of leads that book within 30 days |
| Speed to lead | First outreach attempt time − receipt time |
| Response rate | Leads that replied ÷ leads contacted |
| Repeat contact rate | Repeat submissions ÷ distinct submissions |
| Cost per booking | Spend after credits ÷ bookings |
| Return on ad spend | Completed job revenue ÷ spend after credits |

### Recover credits

The demo flags a shared phone or email at one business within 45 days. Verify the job and address. Attach both billed IDs and timestamps, then track the deadline and any credits received.

### Catch silent failures

Alert on unusual drops in leads, spikes in validation errors or slow emails. Send a scheduled test lead to a controlled inbox. Verify the receipt, database row and email arrival.
