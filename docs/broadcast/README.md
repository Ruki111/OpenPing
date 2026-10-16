# WhatsApp broadcast — short summary

**Meta has no “broadcast” API.** A WhatsApp campaign is something *you* build: one approved template message, sent one Graph API call at a time, to many opted-in phone numbers, with a queue, rate limits, and webhooks for delivery.

## How it works in one paragraph

1. User opts in (consent).  
2. You create a **message template** in Meta Business Manager; Meta reviews and approves it.  
3. Outside the 24-hour customer-service window you may **only** send that approved template (not free-form text).  
4. Your app loops recipients: `POST /{phone-number-id}/messages` (or `/marketing_messages` for marketing / MM Lite) with `type: template`.  
5. Meta returns a `wamid` per message; later webhooks move status: sent → delivered → read / failed.  
6. Limits apply: business messaging tiers (e.g. 250 → 2k → 10k → 100k → unlimited business-initiated conversations per rolling 24h), Cloud API throughput, and **per-user marketing frequency caps** (failed delivery often shows as error `131049`).

## Campaign vs broadcast (one line)

- They are **not** the same.  
- **Broadcast** = one send job (template → many phones → delivery statuses).  
- **Campaign** = the parent program (plan, audience, schedule, tracking).  
- **Broadcast is a subset of campaign** (campaign can contain one or more broadcasts).  

What we have / don’t have on broadcast: [openping.md](./openping.md#what-we-have-right-now).  
Full explanation + polishing checklist: [campaign-vs-broadcast.md](./campaign-vs-broadcast.md).

## Start here for implementation

| File | What it covers |
|------|----------------|
| **[PLAN.md](./PLAN.md)** | **Master plan (v3)** — critique of earlier drafts, locked decisions, MVP Phases 0–4 (implemented), self-critique and backlog. |

## Docs in this folder

| File | What it covers |
|------|----------------|
| [how-it-works.md](./how-it-works.md) | End-to-end model: windows, templates, send loop, limits, pricing shape, webhooks |
| [open-source-patterns.md](./open-source-patterns.md) | How OSS / products implement campaigns (queues, throttling, analytics) |
| [openping.md](./openping.md) | **What we have / don’t have right now**, plus how OpenPing maps onto Meta |
| [campaign-vs-broadcast.md](./campaign-vs-broadcast.md) | Campaign vs broadcast, polishing features for successful + trackable campaigns |
| [PLAN.md](./PLAN.md) | Finish & refine broadcast — detailed plan (no code yet) |

## Can OpenPing broadcast today?

**Yes**, for the core flow: connect Meta → approved template → pick contacts → send → track delivery.  
That is a **broadcast**, with a durable worker, scheduling, pause/cancel, test send and STOP opt-out. Full **campaign** polish (named campaigns, segments, multi-run tracking) is listed in [campaign-vs-broadcast.md](./campaign-vs-broadcast.md).  
Feature checklist: [openping.md](./openping.md#what-we-have-right-now).

## Mental model

```
Audience + approved template + variables
        ↓
Your “broadcast / campaign” row (your DB only)
        ↓
Worker: for each phone → Meta Cloud API (1 message)
        ↓
Webhooks update per-recipient delivery
```

WhatsApp consumer “Broadcast lists” (in the phone app) are **not** the Business Platform. Official B2C campaigns always go through Cloud API / BSP + templates.
