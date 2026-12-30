# Angi lead demo in seven minutes

> Jamie Rivera needs a move-out clean. Let’s follow the request to Sparkle Cleaning, then see what happens if Angi retries or Jamie fills out another form.

## Before sharing your screen

- After [setup](README.md#local-setup), stop any older version with `./run.sh --stop`. Run `MAIL_MODE=preview ./run.sh --demo --tunnel` for a rehearsal or `./run.sh --tunnel` to reuse [configured Gmail](README.md#gmail-setup). Leave the terminal running.
- Check the [dashboard](http://127.0.0.1:8001) sidebar. **Preview mode** saves emails locally. **Live · Gmail** sends real mail. Turn off **Show sample leads** to hide fictional examples. Earlier tests persist across restarts.
- Open **Angi webhook** and confirm **Public ngrok endpoint**. Keep the dashboard on your machine and keep `.env` and Gmail credentials off screen. Show **Tenants** to introduce the three demo accounts.
- To start with an empty inbox, choose **Lead inbox → Clear leads → Back up and clear**. This backs up all tenants in the current database, clears their histories and cancels pending jobs. An old request can send another introduction after the reset.

## 1. Submit Jamie’s first lead · 90 seconds

Choose **Lead inbox → Test lead**. Keep **Sparkle Cleaning** (`123456`), **Jamie Rivera** and **House Cleaning**. Set **Customer notes** to “I’m moving out Friday. Can you clean the house Thursday?”

Keep the fresh fictional phone and request ID under **Address, phone and request ID**. In preview, use a fresh fictional email. Gmail offers a fresh `+tag` address that reaches the sender’s inbox. For other live providers, enter an approved test address. Submit and confirm any live send.

Show the job number, **Raw JSON**, **Lead details** and **Email**.

> The Angi account ID picks the business. The correlation ID identifies this submission. We save the lead and email task together before returning our job number. The email asks Jamie to suggest appointment times.

Point out when the lead arrived. The first outreach time records when the sender picked up a live job. **Accepted** means the provider accepted it. Check the recipient’s inbox to confirm delivery. Previews and suppressed leads have no live attempt.

## 2. Simulate a lost response · 45 seconds

Click **Replay request**. Show the same job number and increased retry count.

> Angi missed our receipt and sent the exact same request again. There’s still one lead and one introduction.

## 3. Simulate Jamie submitting again · 75 seconds

Click **Repeat lead**. The form generates a new correlation ID. Keep Jamie’s details and submit. Show the new job number, **Suppressed** email and **Credit review**. Compare the linked lead, matching fields and dates. **Mark reviewed** closes the local review. **Reopen review** reverses that decision.

> Two submissions, one introduction. We check this business’s previous 45 days by default. Either phone or email can match, even if phone formatting or email capitalization changes. A family might share a phone, so a person should check both jobs. The app flags possible credits for review. It never files a claim or guarantees a refund.

## 4. Check business rules · 60 seconds

Both checks can send real mail in live mode.

- From Jamie’s original lead, choose **Repeat lead**. Switch to **Denver Plumbing** (`789012`) and enter “My kitchen sink is leaking.” Keep Jamie’s contact details. Denver gets a separate introduction if it has no recent match.
- Choose **Test lead → Reliable HVAC** (`345678`). Use fresh contact details and ZIP `46203`. This example business serves `87111` and `87122`. Show the ZIP flag in **Credit review**. That flag alone still allows the introduction.

## 5. Hand curl to the interviewer · 2 minutes

> The buttons use the same intake code locally. Now you can act as Angi from your laptop.

1. **Host** — On **Angi webhook**, select Sparkle Cleaning and **New example**. In live mode leave **Recipient** blank. Use **Copy curl** to share the command. It already contains the full URL and a fresh phone and ID. Send **Copy API key** privately.
2. **Interviewer** — Paste into Bash or Zsh, press Enter, paste the hidden webhook key and press Enter again. If prompted, enter your own approved email address. In live mode the app automatically emails a fresh contact. No project setup is required on your laptop.
3. **Together** — Match the HTTP 200 job number to the receipt on the webhook page. Click it to inspect the lead. Run the identical command with the same recipient for the same number. Change only `Description` for HTTP 409. The original stays intact.
4. **Optional repeat** — Click **New ID only**, then **Copy curl**. The contact now has a different submission ID. Expect a new job, a review and no second email.

For a custom client, use **Copy URL**, **Copy JSON** and the two headers on the page. Replace the example email with an approved address in live mode. A [standalone curl example](README.md#send-your-own-lead) is also available.

Optional checks include a wrong key for HTTP 401, invalid `Email` or account `"999999"` for HTTP 422. None saves a lead. Stop the host with Ctrl+C and close any separately started tunnel.

## Discussion after the demo

### Improve conversion

- Queue the personalized reply as soon as the lead is saved. Track time from receipt to provider acceptance and flag requests waiting longer than a proposed one-minute target.
- Add real availability from the tenant’s calendar and offer two slots. Follow up through a permitted channel, stopping on reply, booking or opt-out. Compare booking rates across message variants.

### Measure booked jobs

- Pass the lead ID into the booking system. Store the tenant, source, service, lead cost, credits, contact times, reply, booking ID, cancellation, completion and revenue.
- For leads received in the same week, count the share that book within 30 days. Exclude webhook retries and attribute each booking once. Compare response times, booking rates and net spend per booking by tenant and service.

### Recover credits

- The prototype links repeat submissions for the same tenant by phone or email. Compare the service, address and dates before treating them as the same job.
- Match both requests to billed lead IDs and charges. Generate a review packet with the timestamps and matching fields. Remind staff before the deadline and reconcile approved credits against the next invoice.

### Detect integration failures

- Count validation errors by field and alert on sudden changes or unusually low lead volume. Keep rejected requests in restricted storage for diagnosis and safe replay after a fix.
- Send a scheduled test lead to an isolated test tenant and controlled inbox. Verify the HTTP receipt, stored row and email arrival. Alert on a missing step, slow queue or provider failures.
