# Inbox: design and build plan

Status: **design approved, not built.** Written 19 October 2026 from Meta's Cloud API documentation (fetched that day), Chatwoot's WhatsApp channel source, and OpenPing's code. It covers enough to start building; the [build steps](#build-steps) are the order to do it in.

Background study: [incoming-message-handling.md](incoming-message-handling.md). Webhook basics: [whatsapp-webhooks.md](whatsapp-webhooks.md), [whatsapp-webhook-event-types.md](whatsapp-webhook-event-types.md).

## What we are building

Two features:

1. **Chat inbox.** Every message a customer sends to our WhatsApp number is stored and shown in the dashboard as a conversation. Users can read conversations and reply: text, media, reactions, replies to a specific message, and templates.
2. **Raw webhook inbox.** Every webhook Meta sends is stored as received, before any processing, so that a handler bug or an unsupported payload can be fixed and replayed instead of being lost.

Decisions (19 October 2026):

| Question | Decision |
| --- | --- |
| Inbox in the product? | Yes |
| Read only, or reply too? | Read and reply |
| Message from a number not in contacts | Create the contact automatically |
| What to store | Every message type, including media files |
| Who can see and reply | Every logged-in user |

Not in this version: conversation assignment, open/resolved status, private notes, typing indicators, labels, canned replies, chatbots, WhatsApp Business app coexistence (`smb_message_echoes`), and group chats. Add them when needed; the schema below leaves room.

## How Meta's side works

### Receiving

Customer messages arrive on the same `messages` webhook field we already subscribe to for delivery statuses. One POST can carry several entries, changes and messages; `statuses[]` and `messages[]` can both appear.

```json
{"object": "whatsapp_business_account",
 "entry": [{"id": "<WABA_ID>", "changes": [{"field": "messages", "value": {
   "messaging_product": "whatsapp",
   "metadata": {"display_phone_number": "15550783881", "phone_number_id": "106540352242922"},
   "contacts": [{"profile": {"name": "Sheena Nelson"}, "wa_id": "16505551234", "user_id": "US.1349…"}],
   "messages": [{"from": "16505551234", "from_user_id": "US.1349…",
                 "id": "wamid.HBgL…", "timestamp": "1749416383",
                 "type": "text", "text": {"body": "Does it come in another color?"}}]}}]}]}
```

Common fields on every message: `from` (customer phone), `id` (wamid), `timestamp` (Unix seconds, string), `type`, and optionally:

- `context`: `id` (the wamid being replied to, or the message whose button was tapped), `from`, `forwarded`, `frequently_forwarded`, `referred_product`.
- `referral`: present when the chat started from a Click-to-WhatsApp ad (`source_url`, `source_id`, `headline`, `body`, `media_type`, `ctwa_clid`, …).
- `errors[]`: on `unsupported` messages.

Message types and their content:

| `type` | Content fields | Store as |
| --- | --- | --- |
| `text` | `text.body` | text |
| `image` | `image.{id, mime_type, sha256, caption, url?}` | media + caption |
| `video` | `video.{id, mime_type, sha256, caption, url?}` | media + caption |
| `audio` | `audio.{id, mime_type, sha256, voice, url?}`; `voice: true` = voice note | media |
| `document` | `document.{id, mime_type, sha256, filename, caption, url?}` | media + filename + caption |
| `sticker` | `sticker.{id, mime_type, sha256, animated, url?}` | media |
| `location` | `location.{latitude, longitude, name, address, url}` | payload |
| `contacts` | `contacts[]` vCard-like: `name.formatted_name`, `phones[].{phone, wa_id}`, `emails[]`, `org`, … | payload |
| `button` | `button.{text, payload}` (quick-reply on a template) + `context.id` | text = `button.text` |
| `interactive` | `interactive.button_reply.{id, title}` or `list_reply.{id, title, description}` | text = title, payload |
| `reaction` | `reaction.{message_id, emoji}`; no `emoji` = reaction removed | reaction on the target message |
| `order` | `order.{catalog_id, product_items[]}` | payload |
| `system` | `system.{type, body, wa_id, user_id, previous_user_id}`; `type` is `user_changed_number` or `user_changed_user_id` | update the conversation's identity, plus a system line |
| `unsupported` | `unsupported.type` (`edit`, `poll_creation`, …) + `errors[]` (131051 type unknown, 131060 unavailable) | placeholder "Message type not supported" |

Anything else: store it with its raw payload and show a placeholder. Never fail the whole webhook on a type we don't know.

### Customer identity: phone numbers may be missing

Meta is rolling out usernames and **business-scoped user IDs (BSUIDs)**:

- Since April 2026, `contacts[].user_id` and `messages[].from_user_id` carry the BSUID, for example `US.13491208655302741918`.
- `from` and `wa_id` are **omitted** when the customer uses a username and hasn't shared their number with us. Sharing happens through a message or call in the last 30 days, or a contact-book entry.
- `profile.username` appears when the customer has one.
- A changed phone number creates a new BSUID and sends a `system` message with `previous_user_id`.
- Since July 2026, we can send to a BSUID with `"recipient": "<BSUID>"` instead of `"to"`. Authentication templates can't be sent to BSUIDs; error 131062 means "BSUID not supported for this message type".

So a conversation is keyed by BSUID when we have one, with the phone stored alongside when known. We send by phone when we have it, otherwise by `recipient`. This needs a Graph API version that supports it: we pin **v21.0** (`settings.meta_graph_version`); Meta's current examples use **v26.0**. Bump it in step 1 and re-run the template and broadcast tests.

### Media

Incoming media gives us a media `id` and, rolling out since November 2025, a direct `url`. The id **expires after 7 days**, so we must download and keep our own copy:

1. `GET /{media-id}` returns `{url, mime_type, sha256, file_size, id}`. The `url` **expires after 5 minutes**.
2. `GET <url>` with `Authorization: Bearer <token>` returns the file bytes. On 404, fetch a new URL and retry.
3. Check `sha256`.

Incoming media can be up to 100 MB. Larger files arrive as error 131052.

Outgoing media: upload with `POST /{phone-number-id}/media` (multipart `file`, `type`, `messaging_product=whatsapp`), then send by `id`. The id is valid for 30 days. `upload_message_media` in `whatsapp/client.py` already does this for broadcasts. Limits:

| Kind | Types | Max |
| --- | --- | --- |
| Image | JPEG, PNG | 5 MB |
| Video | MP4, 3GPP (H.264 + AAC) | 16 MB |
| Audio | AAC, AMR, MP3, M4A, OGG (Opus, mono) | 16 MB |
| Document | PDF, TXT, DOC(X), XLS(X), PPT(X) | 100 MB |
| Sticker | WebP | 100 KB static, 500 KB animated |

### Sending

All sends are `POST /{phone-number-id}/messages` with `messaging_product: whatsapp`, `recipient_type: individual`, and `to` (or `recipient`):

| Kind | Body |
| --- | --- |
| Text | `"type": "text", "text": {"body": "…", "preview_url": true}` (max 4096 characters) |
| Media | `"type": "image", "image": {"id": "<media-id>", "caption": "…"}`; same shape for video, audio (no caption), document (+ `filename`), sticker |
| Reply to a message | Any of the above plus `"context": {"message_id": "<wamid>"}` |
| Reaction | `"type": "reaction", "reaction": {"message_id": "<their wamid>", "emoji": "👍"}`. Only on messages they sent us, under 30 days old, and not on a reaction. A reaction gets only a `sent` status, never `delivered` or `read`. |
| Template | As broadcasts do today (`send_template_message`) |
| Mark as read | `{"status": "read", "message_id": "<their wamid>"}` returns `{"success": true}`. It marks earlier messages read too, must be within 30 days, and the customer sees blue ticks. |

The response is `{"contacts": [{"input", "wa_id"}], "messages": [{"id": "<wamid>"}]}`. As with broadcasts, success means accepted, not delivered. Delivery arrives as `statuses[]` webhooks keyed by that wamid.

### The 24-hour customer service window

- A message from the customer opens a 24-hour window, and each new message from them resets it.
- Inside the window we can send anything.
- Outside it, only approved **templates**. A free-form send fails with **131047** ("more than 24 hours have passed since the recipient last replied").
- Chatwoot measures the window from the latest incoming message; agent replies don't extend it. We do the same, using Meta's `timestamp` on that message.
- Click-to-WhatsApp ads open a free entry-point window of up to 7 days. Treat it as 24 hours in v1, which is the safe side.

Cost, per Meta's pricing page on 19 October 2026:
- Pricing is per message.
- Free-form service replies are free for the first 1,000 per number per month and charged after that from 1 October 2026.
- Utility templates sent inside the window are charged from 1 October 2026.
- Customer messages to us are never charged.

## How Chatwoot does it

Chatwoot is the most widely used open-source WhatsApp inbox. What we take from `app/services/whatsapp/incoming_message_base_service.rb` and the related files:

- **Deduplication:**
  - skip the message if one with the same `source_id` (wamid) already exists;
  - also take a Redis `SET NX` lock on the wamid, so two workers can't both insert it.
  - We use a unique index on `wamid` instead: the same guarantee without Redis.
- **Contact:**
  - found by the normalized `wa_id`, or created from `profile.name`;
  - a later profile name replaces the stored name only while the stored name is still just the phone number.
- **Conversation:** reuse the latest non-resolved conversation for that contact and inbox, otherwise create a new one.
- **Statuses:**
  - looked up by `source_id`; ignored if unknown;
  - a failed status stores `"code: title"` as the message's external error.
- **Media:**
  - downloaded with the channel's token from the media id;
  - captions become the message text;
  - location and contacts are stored as attributes, not files.
- **Unsupported types** are stored as a placeholder, so the conversation still shows that something arrived.
- **Reply context:** `context.id` is stored as `in_reply_to_external_id` and resolved to the local message when it exists.
- **Reply window:** `can_reply?` is true only while the latest incoming message is less than 24 hours old.
- **Unread count:** incoming messages newer than `agent_last_seen_at`.

Our differences: one shared inbox for all users, no assignment, no Redis, and no open/resolved status in v1.

## What OpenPing has today

- **Webhook handling:** `POST /webhooks/whatsapp` verifies `X-Hub-Signature-256`, then handles three things in one transaction (`webhooks/controller.py`): template events, delivery statuses (`_handle_status` → `delivery.py`) and STOP/START keywords (`_handle_inbound`). Every other customer message is discarded, and nothing raw is kept.
- **Connection:** there is one deployment-wide WhatsApp connection (`whatsapp_connections`: `waba_id`, `phone_number_id`, `connected_by`).
- **Contacts:** owned per user (`contacts.owner_id`), with the phone as JSONB `{country_code, number}`. There is no unique constraint.
- **Sending:** `whatsapp/client.py` has `_request`, `send_template_message` and `upload_message_media`. The sender's error classification (temporary, unknown outcome, permanent) is in [message-lifecycle-decision.md](message-lifecycle-decision.md#error-categories).
- **No file storage:** broadcast media goes straight to Meta.

## Design

### Ownership

The inbox belongs to the WhatsApp connection, not to a user: every logged-in user sees every conversation.

Contacts are per user, so a contact created automatically is owned by the user who connected WhatsApp (`whatsapp_connections.connected_by`). If that is empty, it goes to the first admin.

A conversation also links to an existing contact with the same number in that owner's list, if there is one. If several users have the number in their own lists, those contacts are not linked; the conversation shows the WhatsApp profile name.

### Raw webhook inbox

```sql
CREATE TABLE webhook_events (
    id           BIGSERIAL PRIMARY KEY,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    body_sha256  TEXT NOT NULL,          -- of the raw bytes
    body         JSONB NOT NULL,         -- parsed body, kept as Meta sent it
    processed_at TIMESTAMPTZ,            -- NULL until handled successfully
    attempts     INT NOT NULL DEFAULT 0,
    last_error   TEXT
);
CREATE INDEX ix_webhook_events_unprocessed ON webhook_events (received_at) WHERE processed_at IS NULL;
```

The flow for each POST:
1. Verify the signature. A bad signature gets 401 and is not stored, so it can't fill the table.
2. Insert the event and commit it in its own transaction. If that commit fails, return 503, and Meta retries.
3. Process the event in a second transaction, exactly as today, then set `processed_at`. If processing raises, record `last_error`, roll back, and still return 200, because we have the event.
4. A background loop retries events still unprocessed after 1 minute, with backoff, up to 10 attempts. After that the event stays visible for a fix and a manual replay.
5. Prune processed events older than 7 days in batches. That is enough to replay a bug found within a week.

Why there's no unique index on `body_sha256`: Meta retries resend identical bytes, and processing is idempotent (unique wamids, receipt priorities, opt-out upserts). Storing a retry twice is harmless; the hash is only for finding duplicates.

Size: one row per POST, not per message, and Meta batches statuses. A large campaign still produces a few rows per recipient. Watch the table size during the 60-lakh test. If Postgres can't cope, the same table moves to ClickHouse the way `message_events` did.

### Chat tables

```sql
CREATE TABLE conversations (
    id               BIGSERIAL PRIMARY KEY,
    waba_id          TEXT NOT NULL,
    phone_number_id  TEXT NOT NULL,      -- our business number
    customer_key     TEXT NOT NULL,      -- BSUID if known, else wa_id
    wa_id            TEXT,               -- customer phone digits, when shared
    user_id          TEXT,               -- BSUID, when present
    username         TEXT,
    profile_name     TEXT,
    contact_id       INT REFERENCES contacts(id) ON DELETE SET NULL,
    last_message_at  TIMESTAMPTZ,        -- ordering of the conversation list
    last_preview     TEXT,               -- "📷 Photo", first 100 chars of text…
    last_inbound_at  TIMESTAMPTZ,        -- Meta's timestamp; drives the 24h window
    last_read_at     TIMESTAMPTZ,        -- shared by all users: unread = inbound after this
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (phone_number_id, customer_key)
);
CREATE INDEX ix_conversations_last_message ON conversations (last_message_at DESC);

CREATE TABLE inbox_messages (
    id               BIGSERIAL PRIMARY KEY,
    conversation_id  BIGINT NOT NULL REFERENCES conversations(id),
    direction        TEXT NOT NULL,      -- 'in' | 'out'
    wamid            TEXT UNIQUE,        -- NULL only for an outgoing send Meta never accepted
    type             TEXT NOT NULL,      -- Meta's type: text, image, …, unsupported
    text             TEXT,               -- body, caption, button title
    payload          JSONB,              -- the type's object as Meta sent it (location, contacts, interactive, order, errors, referral)
    reply_to_wamid   TEXT,               -- context.id / context.message_id
    media            JSONB,              -- {meta_id, mime_type, sha256, filename, size, path, error}
    status           TEXT NOT NULL,      -- in: RECEIVED; out: PENDING, IN_FLIGHT, SENT, DELIVERED, READ, FAILED
    error_code       INT,
    error            TEXT,
    sent_by          INT REFERENCES users(id),
    request_key      TEXT,               -- idempotency for sends (owner of the key = sent_by)
    provider_ts      TIMESTAMPTZ,        -- Meta's timestamp
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (sent_by, request_key)
);
CREATE INDEX ix_inbox_messages_conversation ON inbox_messages (conversation_id, id);
CREATE INDEX ix_inbox_messages_media_pending ON inbox_messages (id) WHERE media->>'path' IS NULL AND media IS NOT NULL;
```

Reactions are rows of `type = 'reaction'`, with `reply_to_wamid` set to the target and `text` holding the emoji (empty means removed). The UI shows the latest reaction per sender on the target message, not as a separate bubble.

### Receiving flow

For each `messages[]` item in a `messages` change, inside the webhook's processing transaction:

1. **Check the number.** Ignore the message (it stays in the raw inbox) unless `metadata.phone_number_id` is our connected number and the entry's WABA is ours.
2. **Find the conversation.**
   - The key is `from_user_id` if present, else `from`.
   - Upsert the conversation on `(phone_number_id, customer_key)`.
   - Update `profile_name`, `username` and `wa_id` when they are present.
   - When we first learn a BSUID for a phone-keyed conversation, keep the row and set `user_id`. The key never changes; we look up by either value.
3. **Create the contact.** If the conversation has no contact and we know the phone, find or create one: owner as above, `name = profile_name or phone`, and phone split into `{country_code, number}` (reuse `phone_digits` and the contacts parser).
4. **Store the message.**
   - `INSERT … ON CONFLICT (wamid) DO NOTHING`. A duplicate webhook stops here.
   - Then update the conversation's `last_message_at`, `last_preview` and `last_inbound_at`, taking the maximum, so a late message can't move them backwards.
5. **Special types.**
   - `system`: update `user_id` or `wa_id`, and store a system line.
   - `reaction`: store as above.
   - `unsupported`: store with `errors`.
6. **Opt-out keywords.** Keep `_handle_inbound`'s STOP/START logic. It now runs alongside storing the message, not instead of it.

Media is not downloaded in the webhook request. Downloading can take seconds per file, and Meta wants a quick 200. The message is stored with `media.meta_id` and no `path`. A background loop then:
- downloads it as described above;
- saves it to `MEDIA_DIR/<yyyy>/<mm>/<message-id>-<sha256 prefix>`;
- sets `path` and `size`.

It retries with backoff. After 7 days the id is dead, so it stores `media.error = "expired"`.

### Sending flow

`POST /inbox/conversations/{id}/messages` with an `Idempotency-Key` header and a body of:
`{type: text|image|video|audio|document|sticker|reaction|template, text?, media_upload_id?, filename?, reply_to?, emoji?, template_id?, variables?}`.

1. **Idempotency.** A repeated key returns the same row, like broadcast creation.
2. **Window check.** For anything except `template` and `reaction`:
   - the send needs `last_inbound_at > now() − 24h`;
   - otherwise return 409, "The 24-hour window is closed. Send a template."
   - Meta's 131047 is still handled, in case our clock and Meta's disagree.
3. **Record and commit before sending.** Insert the row as `IN_FLIGHT` and commit it before calling Meta, the same rule the sender follows. A crash then leaves a visible unknown outcome, never a silent resend.
4. **Call Meta.**
   - Use the existing `_request`.
   - Address the customer with `to` (wa_id) if known, else `recipient` (BSUID).
   - Add `context.message_id` for a reply.
5. **Handle the outcome.** Reuse `sender.py`'s classification:
   - a wamid comes back: `SENT`;
   - permanent error: `FAILED`, with code and message;
   - timeout or 5xx: stays `IN_FLIGHT`, shown as "Outcome unknown, check before resending";
   - rate limit: `FAILED`, with a "try again" message. No queue for single messages.
6. **Delivery status.** Later `statuses[]` webhooks update the row by wamid. `_handle_status` gets one more `UPDATE inbox_messages … WHERE wamid = :w AND rank(status) < rank(:new)`, with the same `SENT < FAILED < DELIVERED < READ` order as broadcasts.

Uploading: `POST /inbox/media` (multipart) checks type and size against the table above, keeps a local copy under `MEDIA_DIR`, uploads to Meta, and returns `{media_upload_id}`. The upload id points at a short-lived row or file holding the Meta media id and local path. Upload and send are separate so the UI can show progress.

Templates outside the window reuse `_sendable_template` and `build_components` from broadcasts, with the conversation's contact as the variable source.

### Broadcast replies

A customer replying to a broadcast template sends `context.id` = the template's wamid. On receipt we look that wamid up in `broadcast_recipients.message_id`. If it is there, the message gets `payload.broadcast = {id, name, template_name}`, and the UI shows "Reply to broadcast *Summer sale*".

We do **not** copy every broadcast message into `inbox_messages`. That would be 60 lakh rows per campaign for conversations that mostly never start.

### Read state

- **Unread count:** inbound messages after `conversations.last_read_at`. The count is shared, because the inbox is shared.
- **Opening a conversation:** sets `last_read_at = now()`, and sends Meta "mark as read" for the latest inbound wamid if it is under 30 days old. That shows the customer blue ticks. This call is best effort: a failure is logged and nothing else happens.

### API

All endpoints need a login (any user).

| Method and path | Purpose |
| --- | --- |
| `GET /inbox/conversations?q=&unread=&before=` | List conversations, newest first, keyset-paginated on `last_message_at, id`. Includes name, phone, preview, unread count and `window_open_until`. |
| `GET /inbox/conversations/{id}` | One conversation plus its contact |
| `GET /inbox/conversations/{id}/messages?before=<id>&limit=50` | Messages, newest first |
| `POST /inbox/conversations/{id}/read` | Mark read (above) |
| `POST /inbox/conversations/{id}/messages` | Send (above) |
| `POST /inbox/media` | Upload an attachment |
| `GET /inbox/media/{message_id}` | Stream a stored file with an auth check (`Content-Disposition` and the stored MIME type, `nosniff`) |
| `POST /inbox/conversations` `{contact_id}` | Start a conversation with a contact. Only a template is allowed until they reply. |
| `GET /webhooks/events?unprocessed=1`, `POST /webhooks/events/{id}/replay` | Raw inbox: list and replay. `MANAGE_WHATSAPP` permission. |

**Live updates:** the UI polls `GET /inbox/conversations` every 5 seconds and the open conversation's messages every 3 seconds, using `after=<last id>`. That is cheap with the indexes above. Move to Server-Sent Events if polling load shows up.

### Frontend

A new route, `/dashboard/inbox`, with:
- a conversation list on the left: search, unread badge, preview, time;
- the thread on the right: bubbles by direction, media previews, reply quotes, reactions, and delivery ticks for outgoing messages;
- a composer: text, attachment, reply-to, emoji reaction;
- a template picker. It replaces the composer while the window is closed, with a banner: "Customer last wrote 26 hours ago, only templates can be sent."

### Security and privacy

- Media files are served only through the authenticated endpoint, never from a public path.
- Stored MIME types are checked against the upload allowlist when served. `X-Content-Type-Options: nosniff` is set, and anything outside images, video and audio is sent as `Content-Disposition: attachment`.
- Message text is rendered as text, never as HTML.
- The raw webhook inbox holds message content. It is readable only with `MANAGE_WHATSAPP`, and pruned after 7 days.
- Retention: keep chat messages and media until deleted. Add a retention setting when there is a policy; see [messaging-data-retention.md](messaging-data-retention.md).

### Storage

Add `MEDIA_DIR` (default `/data/media`) and a `media_data` Docker volume, the same way as `clickhouse_data`. Back it up with the database.

S3 is the upgrade path when there is more than one API server; an `aws_credentials` table already exists but nothing uses it yet.

## Build steps

One commit each, like the ClickHouse work:

1. **Raw webhook inbox:** `webhook_events`, store-then-process, the retry and prune loop, list and replay endpoints. Bump the Graph version and re-run all tests.
2. **Inbound storage:**
   - the `conversations` and `inbox_messages` tables;
   - receiving every message type;
   - automatic contacts and BSUID handling;
   - broadcast-reply linking;
   - keeping STOP/START.
3. **Media:** `MEDIA_DIR` and its volume, the download loop, and the authenticated media endpoint.
4. **Read API:** list, thread, and mark-read (including Meta's read receipt).
5. **Sending:**
   - text, reply and media upload or send, reactions, templates;
   - the window check, idempotency key, and outcome classification;
   - status webhooks updating inbox messages.
6. **Frontend inbox page.**
7. **Tests and a live test:**
   - duplicate and out-of-order webhooks;
   - every message type from fixtures;
   - BSUID-only senders and `system` identity changes;
   - closed window gives 409, and Meta's 131047 gives `FAILED`;
   - an unknown outcome is never resent;
   - expired media, and replay of a failed raw event;
   - then a live exchange with the test number (91 7735322819).

## Open risks

- **BSUID:** we haven't received a BSUID-only webhook yet. The design follows Meta's documentation; the live test will show what actually arrives.
- **Graph version bump (v21 → v26):** this can change template and broadcast behavior. That is why it gets its own commit with the full test run.
- **Size of the raw webhook table at campaign scale:** to be measured, with ClickHouse as the fallback.
- **Media on local disk:** limits us to one API server until media moves to S3.

## Sources

- Meta Cloud API references:
  - [messages webhook](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages), with per-type pages for text, image, audio, video, document, sticker, location, contacts, interactive, button, reaction, system and unsupported;
  - [send messages](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/send-messages), [contextual replies](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/contextual-replies), [reaction messages](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/reaction-messages), [document messages](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/document-messages);
  - [mark as read](https://developers.facebook.com/documentation/business-messaging/whatsapp/messages/mark-message-as-read), [typing indicators](https://developers.facebook.com/documentation/business-messaging/whatsapp/typing-indicators);
  - [media](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/media), [business-scoped user IDs](https://developers.facebook.com/documentation/business-messaging/whatsapp/business-scoped-user-ids), [error codes](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes), [pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing).
- Chatwoot (`develop` branch):
  - `app/services/whatsapp/incoming_message_base_service.rb`
  - `app/services/whatsapp/incoming_message_service_helpers.rb`
  - `app/services/conversations/message_window_service.rb`
  - `app/models/conversation.rb`
  - `app/models/message.rb`
