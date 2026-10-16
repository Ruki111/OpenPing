# How WhatsApp broadcasting actually works (official Meta path)

This is the Business Platform / Cloud API story — what products like OpenPing, Klaviyo, Iterable, Twilio, Gupshup, etc. sit on top of. It is **not** the consumer WhatsApp “Broadcast list” feature in the mobile app.

## 1. There is no bulk-send endpoint

Meta’s Graph API accepts **one recipient per send call**.

What people call a “broadcast”, “campaign”, or “blast” is always:

- a list of phone numbers (audience),
- one approved **template** (and variable mapping),
- your own fan-out (loop / queue / workers),
- your own progress UI and analytics.

Meta stores messages and conversations. **You** store the campaign object.

## 2. Two conversation modes

| Mode | When | What you can send |
|------|------|-------------------|
| **User-initiated (service window)** | User messaged you within the last **24 hours** | Free-form text, media, interactive messages |
| **Business-initiated** | No open window (or you want a structured promo / OTP / update) | **Only** a Meta-approved **message template** |

Broadcasts / marketing campaigns are almost always **business-initiated** → **templates only**. That is why OpenPing’s UI says a broadcast is always a template send.

## 3. Templates (the real product surface)

1. Create a template in WhatsApp Manager / via API (header, body, footer, buttons; placeholders `{{1}}`, `{{2}}`, …).
2. Assign a **category**: typically `MARKETING`, `UTILITY`, or `AUTHENTICATION`.
3. Meta **reviews** it (often minutes; can take longer). Status must be `APPROVED` before send.
4. Quality rating of the template and of the phone number affects deliverability and limit upgrades.
5. Edits re-enter review (Meta limits how often you can edit approved templates).

At send time you fill components (header text/media, body params, button URL params, etc.) and POST a template message.

## 4. The send call (shape)

Conceptually (Cloud API):

```http
POST https://graph.facebook.com/vXX.X/{phone-number-id}/messages
Authorization: Bearer {access-token}
Content-Type: application/json

{
  "messaging_product": "whatsapp",
  "to": "9198XXXXXXXX",
  "type": "template",
  "template": {
    "name": "summer_sale",
    "language": { "code": "en" },
    "components": [ /* header / body / buttons */ ]
  }
}
```

For **marketing**, Meta also exposes a **Marketing Messages** path (often called MM Lite): same payload idea, different edge (`…/marketing_messages`). Products toggle that when the WABA has accepted Marketing Messages terms. Acceptance can improve marketing deliverability; it does not remove consent or frequency-cap rules.

**Response:** Meta accepts the message and returns a WhatsApp message id (`wamid`). That means “accepted for delivery”, not “seen on the phone”.

## 5. Delivery lifecycle (webhooks)

You must subscribe to message status webhooks. Typical progression per recipient:

```
accepted (API 200 + wamid)
  → sent
  → delivered
  → read
  or → failed (+ error code / title)
```

Your campaign UI should track **per recipient**, keyed by `wamid`, not only a single campaign counter. Counters and webhooks that can fire twice fight each other if you only denormalize.

Common failure themes:

| Code (examples) | Meaning (practical) |
|-----------------|---------------------|
| `131026` / similar | Undeliverable number / not on WhatsApp |
| `131047` | Re-engagement / window issues (context-dependent) |
| `131049` | **Per-user marketing template limit** — Meta capped this person |
| `130429` / `80007` / `4` | Throughput / app rate limits — retry later |
| `131056` | Pair rate limit (too many messages to one user) |

For `131049`, Meta advises waiting **at least ~24 hours** before retrying that user; hammering does not help.

## 6. Limits that shape every campaign product

### A. Business messaging limit (portfolio / phone)

How many **business-initiated conversations** you can start in a **rolling 24 hours**. Industry docs commonly describe tiers along the lines of:

- ~250 → 2,000 → 10,000 → 100,000 → unlimited  

Numbers start low; verification + good quality + volume over time unlock higher tiers. Hitting the cap blocks **new** business-initiated sends until capacity frees.

### B. Cloud API throughput

Rough order of magnitude from BSP docs (e.g. Twilio): default outbound on the order of **tens of messages/second** per sender (often cited ~80 MPS; text-only can be higher on request). Your worker must throttle.

### C. Per-user marketing frequency capping

Meta limits how many **marketing** templates a **person** receives across businesses over a period, based on engagement and inbox health. This is **not** a fixed “3/week” you can compute locally. Excess attempts fail (often `131049`). Utility / auth templates follow different rules; do not misuse categories to dodge marketing caps (Meta polices template category).

### D. Quality rating

Low quality (blocks, reports, poor engagement) can freeze or lower messaging limits and hurt template approval.

## 7. Consent and compliance (non-negotiable)

Official rules require **opt-in** before business-initiated messaging. Platforms enforce:

- store when/how the user consented,
- honor opt-out (STOP / “unsubscribe” language in templates is common),
- do not buy cold lists and blast them,
- respect quiet hours / regional rules where you operate.

US marketing delivery has had special restrictions for `+1` US numbers in Meta’s policy updates — always verify current Meta policy for your markets before large marketing blasts.

## 8. Pricing shape (why campaigns care about category)

WhatsApp pricing has moved toward **per-message** (and historically conversation-based) models that differ by **template category** and **country**. Marketing is usually the expensive tier; utility/auth cheaper. Your campaign layer often estimates cost = f(category, destination country, volume). Exact rates live in Meta’s pricing docs / WhatsApp Manager and change over time — treat them as configuration, not hard-coded forever.

## 9. End-to-end campaign flow (what “broadcast” means in software)

```
1. Connect WABA + phone number (OAuth / embedded signup)
2. Sync templates (APPROVED only are sendable)
3. Build / import audience (E.164 phones, dedupe, consent flags)
4. Pick template + map variables (literals vs per-contact fields)
5. Create Campaign row (draft) — freeze audience snapshot
6. Activate / schedule → enqueue jobs
7. Workers send N messages with concurrency + backoff
8. Persist wamid + status per recipient
9. Webhooks update delivered/read/failed
10. Dashboard: sent / delivered / read / failed / cost estimate
11. Pause / resume / cancel; retries only for transient errors
```

## 10. What Meta does *not* give you

- A named “Campaign” or “Broadcast” resource  
- Automatic CSV fan-out  
- Built-in A/B testing, segments, quiet hours, or unsubscribe CRM  
- Guaranteed delivery past accept  

Those are your product (or your BSP’s product).

## Key takeaway

**Official WhatsApp “broadcasting” = approved templates × per-recipient Cloud API sends × your queue + webhooks + Meta’s limits and consent rules.** Everything else (campaign name, progress bar, CSV upload, scheduling) is application logic on top.
