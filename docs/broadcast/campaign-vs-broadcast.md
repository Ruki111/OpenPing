# Campaign vs broadcast — and polishing for a successful campaign

## Difference: campaign vs broadcast

Meta’s Cloud API has **neither** object. Both words are product language on top of “many template sends.”

**They are not the same. Broadcast is a subset of campaign — not the other way around.**

```
Campaign  (parent — the program)
   └── Broadcast / send  (child — one blast)
   └── Broadcast / send  (optional later blast)
```

| | **Broadcast** | **Campaign** |
|---|----------------|--------------|
| **Everyday meaning** | One blast: same template, many numbers, usually **now** | A planned marketing action: audience, message, **when**, goals, and follow-up |
| **Relationship** | **Subset / child** of a campaign (one execution) | **Parent** that can contain one or more broadcasts |
| **Scope** | The **send job** itself | The **whole effort** around one or more sends |
| **Typical fields** | Template, recipients, progress, delivery statuses | Goal, segment, schedule, A/B variants, budget/cost, reports, replies |
| **In OpenPing today** | This is what we built (`Broadcast` + `BroadcastRecipient`) | Not a separate product yet — we use “broadcast” for the send |
| **In marketing tools** | Often one execution of a campaign (“this send”) | The parent: “Diwali sale 2026” with drafts, schedule, analytics |

**Short version:**

- **Broadcast** = *fire this template at these people* (one run).  
- **Campaign** = *the outreach program* (planning + one or more broadcasts + tracking).  
- You are **not** choosing between two equal Meta features. You build **broadcasts**; “campaign” is the product layer that groups and tracks them.

```
Campaign: "Diwali sale — existing customers"
   └── Broadcast / send #1  (template A, 2 Oct 10:00, 5 000 contacts)
   └── Broadcast / send #2  (reminder template, 5 Oct, non-openers)   ← often later
```

OpenPing today is strong at **one broadcast (one send)**. Moving toward **campaigns** means adding the parent layer: planning, reliability, compliance, and multi-run tracking on top of that.

---

## Polishing features required for a successful campaign

These are the upgrades that turn “we can send” into “we can run and trust marketing campaigns.” Ordered by impact for OpenPing / `broadcast-2`.

### 1. Must-have before you call it a reliable campaign

| Feature | Why it matters |
|---------|----------------|
| **Durable send worker (queue)** | Survives API restarts/deploys; no lost mid-flight work without manual Resume |
| **Consent / opt-in + opt-out** | Meta requires opt-in; marketing without it risks blocks, bans, and bad quality rating |
| **Audience snapshot + dedupe** | Freeze who was targeted at launch; never double-message the same number in one run |
| **Pause / cancel / resume** | Stop a bad blast; resume after rate limits without re-sending people already charged |
| **Clear failure reasons** | Surface Meta codes (`131049` frequency cap, undeliverable, template issues) so ops can act |
| **Webhook delivery tracking** | Know sent vs delivered vs read vs failed — accept ≠ reached the phone |

*(OpenPing already has template-only send, basic dedupe, resume for pending, and webhook-driven delivery. The durable worker and consent gates are the biggest holes for “successful campaign” reliability.)*

### 2. Must-have for *operating* campaigns day to day

| Feature | Why it matters |
|---------|----------------|
| **Schedule + timezone / quiet hours** | Send when people read; avoid night blasts and policy pain |
| **Named campaign + history** | Group sends under one campaign; compare Diwali vs last month |
| **Segments / saved audiences** | “Active buyers”, “opted-in marketing”, tags — not only ad-hoc contact picks |
| **Draft → review → launch** | Freeze audience and template; confirm counts before money and reputation burn |
| **Throttling that respects Meta limits** | MPS / concurrency / backoff so you don’t trip 429 and messaging-tier walls |
| **Pre-flight checks** | Template still `APPROVED`, sending configured, recipient count vs messaging tier, missing variables |

### 3. Must-have for *tracking* campaigns (broadcasts over time)

| Feature | Why it matters |
|---------|----------------|
| **Campaign dashboard** | Per campaign: targeted, sent, delivered, read, failed, reply rate |
| **Per-run detail** | Drill into one broadcast: who failed and why |
| **Aggregate over time** | All campaigns this week/month; template performance |
| **Cost / category awareness** | Marketing vs utility pricing; rough spend by country if possible |
| **Reply / engagement linkage** | Who replied after the blast (opens a 24h window; useful for follow-up) |
| **Export / audit** | CSV of recipients + statuses for support and compliance |

### 4. Nice-to-have polish (strong products, not day-one)

| Feature | Why it matters |
|---------|----------------|
| A/B templates or copy variants | Learn what converts |
| Follow-up / multi-step journeys | Reminder only to non-readers |
| Per-country queues | Fine-tune deliverability and rate limits |
| Quiet-hour and holiday calendars | Regional courtesy |
| Frequency caps **inside** OpenPing | Don’t over-message the same contact across your own campaigns |
| Estimated cost before send | Business confidence |
| Alerts | Slack/email when failure rate spikes or quality drops |

---

## Mapping polish → OpenPing today

| Need | OpenPing now | Target for “campaign-ready” |
|------|--------------|------------------------------|
| One template blast | Yes (`Broadcast`) | Keep |
| Delivery status | Yes (basic + webhooks) | Richer campaign-level rollup |
| Resume pending | Yes | Plus durable queue so Resume is rare |
| Schedule | No | Add |
| Campaign entity (parent of sends) | No — only broadcast rows | Add `Campaign` (or rename/extend) with many runs |
| Consent gate | No | Add before marketing sends |
| Segments | No | Add |
| Analytics over many campaigns | Thin | Campaign list + funnel + exports |

---

## Practical takeaway

- Use **broadcast** for the technical send OpenPing already does.  
- Use **campaign** for the product goal: planned, compliant, measurable outreach.  
- To do **successful campaigns** and **track them**, prioritize: durable worker, consent, schedule, named campaign history, and a tracking dashboard on top of the existing broadcast fan-out.
