# Meta WhatsApp webhooks: verification, subscriptions, callbacks, and signatures

Research date: **19 October 2026**. Scope: the **WhatsApp Business Platform Cloud API** and OpenPing's implementation at the time of review.

This guide explains the protocol, configuration, security, delivery behavior, and operational design needed to receive WhatsApp events reliably. It separates **Meta's documented contract**, **OpenPing's current implementation**, and **recommended engineering decisions**. Recommendations below are plans, not changes made to the application.

## Contents

1. [How the pieces fit together](#1-how-the-pieces-fit-together)
2. [Identifiers, permissions, and credentials](#2-identifiers-permissions-and-credentials)
3. [Endpoint verification: the GET handshake](#3-endpoint-verification-the-get-handshake)
4. [Subscriptions: the three configuration layers](#4-subscriptions-the-three-configuration-layers)
5. [Callback routing and overrides](#5-callback-routing-and-overrides)
6. [Signed POST payloads](#6-signed-post-payloads)
7. [Reading callback payloads](#7-reading-callback-payloads)
8. [Event fields and message types](#8-event-fields-and-message-types)
9. [Delivery reports and outgoing message state](#9-delivery-reports-and-outgoing-message-state)
10. [Retries, batching, duplicates, and ordering](#10-retries-batching-duplicates-and-ordering)
11. [A durable receiver architecture](#11-a-durable-receiver-architecture)
12. [OpenPing code review](#12-openping-code-review)
13. [Lessons from open-source projects](#13-lessons-from-open-source-projects)
14. [Production configuration](#14-production-configuration)
15. [Testing and failure injection](#15-testing-and-failure-injection)
16. [Troubleshooting](#16-troubleshooting)
17. [Decisions and implementation checklist](#17-decisions-and-implementation-checklist)
18. [Sources and research limitations](#18-sources-and-research-limitations)

## 1. How the pieces fit together

A webhook is an HTTP request that Meta sends to our server when an event occurs. It can carry a customer's incoming message, an outgoing message's status, a template change, or an account event. Our server is the **listener** or **receiver**; its public address is the **callback URL**. Meta is the HTTP client for these requests. See [Meta's webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview).

There are two distinct HTTP flows:

| Flow | Method | Why Meta calls us | What we return |
| --- | --- | --- | --- |
| Endpoint verification | GET | To verify a callback URL during configuration | The exact challenge with HTTP 200 after checking the verification token |
| Event delivery | POST | To report subscribed events | HTTP 200 after authenticating and safely accepting the event |

Sending a message is a separate, outgoing Graph API call. Receiving a webhook does not send another message automatically. Any reply, automation, or retry is application behavior we implement.

```mermaid
sequenceDiagram
    participant Admin as App administrator
    participant API as OpenPing
    participant Meta as Meta / Graph API
    participant User as WhatsApp user
    Admin->>Meta: Configure callback URL and verify token
    Meta->>API: GET hub.mode, hub.verify_token, hub.challenge
    API-->>Meta: 200 + exact challenge
    Admin->>Meta: Select webhook fields and subscribe app to WABA
    API->>Meta: Send message through phone_number_id
    Meta-->>API: Send result with wamid, if accepted
    Meta->>User: Attempt message delivery
    Meta->>API: Signed POST: sent / delivered / read / failed
    API-->>Meta: 200 after durable acceptance
    User->>Meta: Send reply
    Meta->>API: Signed POST: incoming message
    API-->>Meta: 200 after durable acceptance
```

The diagram shows a typical sequence. A callback can reach OpenPing before the send response has been saved, and callbacks can be duplicated or reordered. Section 10 explains the consequences.

**Broadcast, webhook, and DLR:** a broadcast is our campaign orchestration across recipients; a webhook is the delivery mechanism for events; a DLR (delivery report) is the message-status information carried in a webhook. Meta's Cloud API sends individual messages; campaign completion and delivery reporting are our responsibility.

## 2. Identifiers, permissions, and credentials

### 2.1 Identifiers

| Value | Meaning | Use in OpenPing |
| --- | --- | --- |
| App ID | The Meta developer application | App-level subscription configuration and operational diagnosis |
| WABA ID | WhatsApp Business Account ID | WABA subscription, templates, account ownership, and receipt scope |
| `phone_number_id` | Meta's ID for a business sender | Sending, inbound routing, and sender-level scheduling |
| Display phone number | Human-readable business number | UI and diagnostics; keep routing based on the provider ID |
| `wamid` | WhatsApp message identifier | Match an accepted send to subsequent status events; deduplicate incoming messages |
| Customer identifier | The sender/recipient identity provided by the applicable event schema | Associate a message with a contact within the correct business context |

Keep provider IDs as strings at API boundaries. Do not interpret `wamid` contents or use it as a campaign ID. Store our own message, attempt, recipient, and campaign IDs separately.

For ordinary `messages` callbacks, `entry[].id` identifies the WABA and `value.metadata.phone_number_id` identifies the business sender. Do not impose that interpretation on every field: the [partner management guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/manage-webhooks) includes `account_update` cases whose entry ID is a business portfolio ID. Route each field according to its own reference.

### 2.2 Credentials have different jobs

| Credential | Source | Purpose | Where it belongs |
| --- | --- | --- | --- |
| Webhook verify token | A random value chosen by us | Compare during the GET handshake | Endpoint configuration and server secret storage |
| App secret | Meta app settings | HMAC authentication of POST bodies | Server-side secret storage |
| Business/system-user access token | Meta authorization flow | Authorized Graph API operations for business assets | Server-side credentials used in outbound requests |
| App access token | Meta app authorization | App-level `/APP_ID/subscriptions` management | Restricted administrative tooling |

The verify token is not the signing key. An access token is not the signing key. Meta does not need a user's OpenPing session cookie to call this endpoint.

If several WABAs subscribe through the same Meta app, the app secret belongs to that app. If several Meta apps feed a receiver, define a trusted endpoint-to-app mapping and verify against that app's configured secret. Tenant identifiers in an unverified JSON body cannot establish trust by themselves.

### 2.3 Permissions and asset access

Meta's [overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview#permissions) specifies `whatsapp_business_messaging` for `messages` webhooks and `whatsapp_business_management` for other WhatsApp webhook fields. Asset access, token permissions, and app ownership must also line up. Meta's [official API collection](https://www.postman.com/meta/whatsapp-business-platform/folder/ozgs3jn/webhook-subscriptions) describes using a system-user token with `whatsapp_business_management` for WABA subscription operations.

Partners onboarding other businesses must obtain the applicable advanced access through App Review. A direct developer managing their own assets has a different authorization setup. Do not apply partner onboarding requirements indiscriminately to every local experiment.

A GET verification success does not verify token permissions, WABA access, subscription fields, or readiness to send messages.

## 3. Endpoint verification: the GET handshake

### 3.1 Request and response

When the callback URL or verify token is configured or edited, Meta calls the endpoint with these query parameters:

```http
GET /webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=OUR_TOKEN&hub.challenge=123456789
```

Implement the following behavior:

1. Require `hub.mode=subscribe`.
2. Compare `hub.verify_token` with the server's configured verification token.
3. Require a challenge value.
4. On success, return HTTP **200** and the challenge itself as the response body.
5. Reject invalid requests with a suitable non-200 response, such as **403**.

Example successful response:

```http
HTTP/1.1 200 OK
Content-Type: text/plain; charset=utf-8

123456789
```

Return the challenge unchanged. A JSON object, JSON-quoted string, HTML page, redirect, login screen, or frontend application shell is not the required response. See [Create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint#get-requests).

### 3.2 What verification proves

The handshake establishes that the configured endpoint can receive the challenge and knows the chosen verify token. It is not authentication of future POST requests. Keep the GET path available after setup because callback changes can trigger verification again.

Use a cryptographically random verify token, store it as a secret, and compare in constant time where practical. Redact `hub.verify_token` from reverse-proxy and application access logs: query strings are commonly logged by default.

### 3.3 Common integration failures

- The public URL points to the frontend rather than the API handler.
- A proxy forwards the wrong path or strips the query string.
- The endpoint redirects between a trailing-slash and non-trailing-slash URL.
- An authentication middleware requires a browser cookie.
- TLS is invalid, self-signed, expired, or missing the certificate chain.
- The configured token differs from the one loaded by a particular API replica.
- The response includes the challenge inside JSON rather than as plain response text.

Check these layers before changing subscription permissions.

## 4. Subscriptions: the three configuration layers

### 4.1 Layer A: callback configuration and verification

Configure the public callback URL and verify token in the Meta app dashboard. Meta currently documents either **WhatsApp → Configuration** or, for the WhatsApp use-case flow, **Use cases → Customize → Configuration**. Dashboard navigation can change; the protocol remains the same. See [endpoint configuration](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint#configure-webhooks).

### 4.2 Layer B: object and field subscriptions

Subscribe the app to the `whatsapp_business_account` object and the required fields. For incoming messages and delivery reports, enable **`messages`**. `sent`, `delivered`, `read`, and `failed` are values inside message status payloads, not four separate subscription fields.

OpenPing also handles these template fields:

- `message_template_status_update`
- `message_template_quality_update`
- `message_template_components_update`
- `template_category_update`

The [Graph API subscriptions edge](https://developers.facebook.com/docs/graph-api/webhooks/subscriptions-edge) can manage app-level configuration programmatically. These operations use app authorization. Schematic examples below use an explicitly selected supported Graph API version; `GRAPH_VERSION` must include the `v` prefix.

```bash
# App subscription inspection: read-only.
curl --request GET \
  "https://graph.facebook.com/${GRAPH_VERSION}/${APP_ID}/subscriptions" \
  --header "Authorization: Bearer ${APP_ACCESS_TOKEN}"

# App subscription configuration: changes callback and field configuration.
curl --request POST \
  "https://graph.facebook.com/${GRAPH_VERSION}/${APP_ID}/subscriptions" \
  --header "Authorization: Bearer ${APP_ACCESS_TOKEN}" \
  --data-urlencode "object=whatsapp_business_account" \
  --data-urlencode "callback_url=${CALLBACK_URL}" \
  --data-urlencode "verify_token=${WEBHOOK_VERIFY_TOKEN}" \
  --data-urlencode "fields=messages,message_template_status_update,message_template_quality_update,message_template_components_update,template_category_update"
```

Review the current configuration and the selected version's reference before applying changes. Do not assume the version in an old example is the version deployed by OpenPing.

### 4.3 Layer C: subscribe the app to each WABA

The app must also subscribe to the particular WABA. This uses **WABA ID**, not phone number ID:

```bash
# Enable this app's subscription on the WABA.
curl --request POST \
  "https://graph.facebook.com/${GRAPH_VERSION}/${WABA_ID}/subscribed_apps" \
  --header "Authorization: Bearer ${META_ACCESS_TOKEN}"

# Inspect apps subscribed to this WABA: read-only.
curl --request GET \
  "https://graph.facebook.com/${GRAPH_VERSION}/${WABA_ID}/subscribed_apps" \
  --header "Authorization: Bearer ${META_ACCESS_TOKEN}"
```

The POST normally returns `{"success": true}`. Inspect the GET response to confirm the expected app ID, rather than only checking that some app is subscribed. Repeat for every WABA onboarded to the app. See [Managing webhooks](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/manage-webhooks) and the [Subscribed Apps API](https://developers.facebook.com/documentation/business-messaging/whatsapp/reference/whatsapp-business-account/subscribed-apps-api).

`DELETE /WABA_ID/subscribed_apps` removes this app's WABA subscription and stops its events for that account. Treat it as an operational configuration change; it is not a diagnostic step to run casually.

### 4.4 Prove the entire chain

A complete test is: verified endpoint → required fields enabled → expected app subscribed to the right WABA → real incoming message or controlled send → signed callback received → correct local state persisted.

A dashboard-generated test demonstrates part of this chain. It does not establish that a real number and WABA are correctly onboarded.

## 5. Callback routing and overrides

### 5.1 Routing precedence

For fields that support overrides, Meta documents this precedence:

```text
Phone-number alternate callback
    → WABA alternate callback
        → app default callback
```

The first configured applicable callback receives the event. Overrides are useful for separate environments and partner/customer routing. They are not a substitute for processing each event's account and sender identity correctly. See [Webhook overrides](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override).

### 5.2 WABA override

After the app is subscribed to the WABA, a configuration request can set:

```http
POST /GRAPH_VERSION/WABA_ID/subscribed_apps
Authorization: Bearer BUSINESS_ACCESS_TOKEN
Content-Type: application/json

{
  "override_callback_uri": "https://hooks.example.com/customer-events",
  "verify_token": "SEPARATELY_CONFIGURED_VERIFY_TOKEN"
}
```

The alternate endpoint must support verification. GET the same edge to inspect the configured `override_callback_uri`.

**Operational detail:** Meta documents that posting a normal WABA subscription without override body parameters removes the WABA override. OpenPing currently makes that kind of subscription request during onboarding. Reconnecting therefore needs care if overrides are introduced later.

### 5.3 Phone-number override

A phone-number override uses a different endpoint and nested configuration:

```http
POST /GRAPH_VERSION/PHONE_NUMBER_ID
Authorization: Bearer BUSINESS_ACCESS_TOKEN
Content-Type: application/json

{
  "webhook_configuration": {
    "override_callback_uri": "https://hooks.example.com/sender-events",
    "verify_token": "SEPARATELY_CONFIGURED_VERIFY_TOKEN"
  }
}
```

Inspect it with `GET /PHONE_NUMBER_ID?fields=webhook_configuration`. Meta documents removing the phone override by setting `webhook_configuration.override_callback_uri` to an empty string.

### 5.4 Overrides do not apply to every event

The official override reference currently lists supported fields including `messages`, `message_echoes`, `calls`, `consumer_profile`, `messaging_handovers`, group event fields, `smb_message_echoes`, `smb_app_state_sync`, `history`, and `account_settings_update`. Availability depends on product features and eligibility.

Template lifecycle fields and account-level fields such as `account_update`, `account_review_update`, and `account_alerts` continue to the app's default callback. Keep that endpoint operational when testing an alternate message callback. Consult the [supported-field list](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override#supported-webhook-fields) when changing routing.

## 6. Signed POST payloads

### 6.1 The authentication calculation

Meta sends a header with this structure:

```http
X-Hub-Signature-256: sha256=HEX_DIGEST
```

The digest is calculated as:

```text
HEX_DIGEST = hex(HMAC-SHA256(key = app_secret, message = exact raw HTTP body bytes))
```

This is HMAC authentication, not a plain SHA-256 checksum and not encryption. Anyone with the app secret can produce a matching HMAC. Keep it confidential. The [WhatsApp endpoint reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint#post-requests) defines the signature contract.

The GET verify token is not part of this calculation. Neither are the URL, query string, access token, or a reconstructed JSON object.

### 6.2 Verify raw bytes before trusting the payload

Read the body once as bytes, verify the signature, then parse and process the JSON. JSON whitespace, escaping, key ordering, and trailing newlines affect the digest even when parsed values are identical.

For example, these bodies require different signatures:

```text
{"object":"whatsapp_business_account"}
{ "object": "whatsapp_business_account" }
```

Reverse proxies and middleware must preserve the body bytes delivered to the verifier. Never calculate the HMAC from `json.dumps(await request.json())`.

### 6.3 Reference validator

The following original example is a stricter standalone validator, not a patch to OpenPing:

```python
import hashlib
import hmac
import re


def valid_meta_signature(
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str,
) -> bool:
    if not app_secret or not signature_header:
        return False
    if re.fullmatch(r"sha256=[0-9a-fA-F]{64}", signature_header) is None:
        return False

    supplied = bytes.fromhex(signature_header[len("sha256="):])
    expected = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).digest()
    return hmac.compare_digest(expected, supplied)
```

Use a constant-time comparison. Reject missing headers, malformed prefixes, invalid hex, incorrect lengths, and mismatched digests. HTTP header names are case-insensitive; the value format still needs validation.

### 6.4 Authenticity, authorization, and replay

After successful HMAC verification, still validate the event's account and sender against the receiver's configured assets. A signature identifies an authorized app context; it is not a database tenant authorization policy.

The HMAC also does not establish that an event is new. A previously valid body can be resent with its valid signature. Deduplicate using durable event/message identifiers and idempotent state updates. Do not reject all old provider timestamps: legitimate retries can arrive days later.

For secret rotation, plan a controlled rollout, an explicitly bounded set of accepted secrets if necessary, and monitoring. Do not assume Meta documents a particular old/new-secret overlap interval; verify that behavior before relying on it. Never fetch secret material from a URL supplied in the request.

### 6.5 Response policy

| Condition | Suggested receiver action |
| --- | --- |
| Valid event durably accepted | HTTP 200 |
| Valid duplicate already accepted | HTTP 200, no repeated side effects |
| Missing or invalid signature | Reject with 401 or 403; do not mutate message data |
| Missing production app secret | Fail closed and alert; OpenPing currently uses 503 |
| Temporary inbox/database failure | Non-200 so Meta can retry |
| Authenticated but unsupported event | Record/quarantine according to policy, then 200 |
| Authenticated malformed payload | Explicitly decide between rejection and durable quarantine; do not silently acknowledge and lose it |

The status choices other than Meta's required success acknowledgment are engineering policy. Meta documents HTTP **200** for a successful webhook; use that exact code instead of assuming every 2xx code has identical delivery semantics.

## 7. Reading callback payloads

### 7.1 Envelope and iteration

For message callbacks, the nesting is:

```text
object: whatsapp_business_account
entry[]
  id: WABA ID
  changes[]
    field: subscribed field name
    value
      messaging_product
      metadata.phone_number_id
      messages[] and/or statuses[] and/or errors[]
```

Iterate **every** entry, change, message, and status. Do not write a general-purpose receiver that only handles `[0]`. Validate container types before iterating and tolerate optional/new fields. [Meta's messages reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) documents the incoming and outgoing forms.

### 7.2 Incoming text example

This is an illustrative fixture using placeholder identifiers:

```json
{
  "object": "whatsapp_business_account",
  "entry": [
    {
      "id": "WABA_EXAMPLE",
      "changes": [
        {
          "field": "messages",
          "value": {
            "messaging_product": "whatsapp",
            "metadata": {
              "display_phone_number": "BUSINESS_NUMBER_EXAMPLE",
              "phone_number_id": "PHONE_ID_EXAMPLE"
            },
            "contacts": [
              {"profile": {"name": "Example customer"}, "wa_id": "CUSTOMER_EXAMPLE"}
            ],
            "messages": [
              {
                "from": "CUSTOMER_EXAMPLE",
                "id": "wamid.INCOMING_EXAMPLE",
                "timestamp": "1792368000",
                "type": "text",
                "text": {"body": "Please share my order status"}
              }
            ]
          }
        }
      ]
    }
  ]
}
```

Store the incoming provider ID, business account, receiving phone ID, customer identity, message type, provider event time, and local receipt time. Resolve contacts within that business context. A phone number alone is insufficient as a global conversation key in a service handling several businesses.

Keep unknown message types available for later processing rather than assuming everything has `text.body`. Media messages generally refer to provider media assets; fetching/downloading attachments belongs in a separate bounded workflow.

### 7.3 Delivery status example

The value below would appear inside a `field="messages"` change in the same envelope:

```json
{
  "messaging_product": "whatsapp",
  "metadata": {
    "display_phone_number": "BUSINESS_NUMBER_EXAMPLE",
    "phone_number_id": "PHONE_ID_EXAMPLE"
  },
  "statuses": [
    {
      "id": "wamid.OUTGOING_EXAMPLE",
      "status": "delivered",
      "timestamp": "1792368010",
      "recipient_id": "CUSTOMER_EXAMPLE"
    }
  ]
}
```

Match `statuses[].id` to the outgoing send's provider ID. Preserve provider time separately from when OpenPing observed or processed the callback. A status does not contain a full copy of our original outgoing message.

### 7.4 Error locations

Handle all three error locations documented in the [messages reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages#errors):

| Location relative to `value` | Meaning |
| --- | --- |
| `errors[]` | System, app, or account problem |
| `messages[].errors[]` | Incoming message processing/type error, including unsupported-message cases |
| `statuses[].errors[]` | Outgoing message send or delivery failure |

Store numeric codes and provider details, including the entire errors array where retention policy allows. Do not classify failures solely by matching English error text. See [error callbacks](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/errors).

## 8. Event fields and message types

The following inventory summarizes the [official overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview#fields), supplemented by the [override reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override#supported-webhook-fields). It is a discovery guide, not a claim that every field is available to every app or enabled in OpenPing.

| Field or family | What to study | OpenPing coverage reviewed |
| --- | --- | --- |
| `messages` | Incoming messages, outgoing statuses, error callbacks | Delivery statuses and inbound STOP/START handling |
| `message_template_status_update` | Approval, rejection, pausing, disabling, and other template events | Existing status mapping for a subset of events |
| `message_template_quality_update` | Template quality changes | Handled |
| `message_template_components_update` | Template content/component changes | Handled through a bounded provider refetch |
| `template_category_update` | Template category changes | Handled |
| `phone_number_name_update` | Display-name review outcomes | No dedicated handler found |
| `phone_number_quality_update` | Phone quality/throughput notifications | No dedicated handler found |
| `account_alerts`, `account_review_update`, `account_update` | Account alerts, reviews, lifecycle, partner or policy events | No dedicated handler found |
| `business_capability_update` | Messaging/account capability changes | No dedicated handler found |
| `security` | Phone security setting changes | No dedicated handler found |
| `user_preferences` | Provider-reported marketing preferences | No dedicated handler found; distinct from locally parsed STOP keywords |
| `history`, `smb_app_state_sync`, `smb_message_echoes` | Business-app coexistence, history/contact synchronization, message echoes | No dedicated handler found |
| `payment_configuration_update` | Payments configuration events | No dedicated handler found |
| `automatic_events`, `partner_solutions` | Feature-specific automatic/partner events | No dedicated handler found |
| Other fields in the override reference | Calls, handovers, consumer profiles, message echoes, group events | Feature-specific; review before extending scope |

Within `messages[]`, routing also depends on message type: text, image, audio, video, document, sticker, location, contacts, interactive replies, buttons, reactions, system notifications, unsupported messages, and additional feature-specific types. Follow the dedicated reference for each type; a field subscription and a message type are different concepts.

For template statuses, do not blindly assign `value.event` to a local status column. The [template status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_status_update) includes events such as `FLAGGED`, `LOCKED`, `ARCHIVED`, and `UNARCHIVED`, which have different implications. OpenPing maps `REINSTATED` to `APPROVED`; several newer/different events need explicit handling or reconciliation.

## 9. Delivery reports and outgoing message state

### 9.1 Meaning of provider statuses

| Provider value | What it establishes | What to record |
| --- | --- | --- |
| `sent` | Meta reports that the message was sent from its servers | Provider ID and event time; delivery remains unconfirmed |
| `delivered` | The message reached the recipient's device | Delivery evidence and time |
| `read` | The message was displayed in the recipient's open WhatsApp chat | Read evidence and time; implies delivery |
| `failed` | Sending or delivery failed | Error code(s), details, attempt association |
| `played` | A voice message was played, where the applicable feature reports it | A separate playback event if supported by our product |

These values and their feature-specific extensions are described in the [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status). OpenPing currently handles the first four and ignores unrecognized status values, including `played`.

An accepted send response with a `wamid` means the request was accepted for processing. It is not evidence of delivery or reading. OpenPing currently represents acceptance as local `SENT`, so the UI/reporting must explain that distinction.

### 9.2 Skipped intermediate notifications

Meta documents that an immediately read message can produce a `read` event without a separate `delivered` event. Therefore:

- Allow direct progression to `READ`.
- Count `READ` as delivered when calculating an inclusive delivery rate.
- Do not require an event for every intermediate state.
- Preserve “delivery observed” and “delivery inferred from read” separately if exact latency reporting requires that distinction.

Absence of a read callback does not prove the customer has not read the message. Likewise, lack of a callback is not proof that a send failed. Use an explicit pending-confirmation/unknown policy.

### 9.3 State projections and attempt history

Recommended design: keep an append-only event/attempt history and derive a current-state projection. Successful delivery evidence must survive late lower-level notifications. An example application projection is:

```text
QUEUED → IN_FLIGHT → ACCEPTED → SENT → DELIVERED → READ
              ↘ UNKNOWN
              ↘ FAILED
```

This is an application design, not a sequence guaranteed by Meta. Some states can be skipped, and errors/timeouts require attempt-aware treatment. Never interpret a finished campaign worker as proof that every recipient received a message.

If retrying a failed message creates a new provider ID, preserve both attempts. Associate each callback with its own attempt before calculating recipient or campaign outcomes.

### 9.4 Optional status fields and API versions

Status callbacks can contain `pricing`, `conversation`, `biz_opaque_callback_data`, and feature-specific recipient fields. Do not require every optional object on every status.

The current [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) describes version-dependent `conversation` behavior and optional pricing data. It also describes per-message pricing and marks `billable` for future deprecation. Avoid copying old example payloads into a universal billing schema.

`biz_opaque_callback_data`, when supported and sent, can carry an application correlation value into the status callback. It is not a provider idempotency key and does not make an uncertain send safe to repeat.

## 10. Retries, batching, duplicates, and ordering

### 10.1 WhatsApp-specific documented behavior

Meta's [WhatsApp overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview#webhook-delivery-failure) and [endpoint guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint#batching) document:

- Successful acknowledgment uses HTTP 200.
- Failed deliveries are retried, with an immediate retry followed by decreasing frequency, for up to **seven days**.
- Unacknowledged updates are dropped after that period.
- POST requests can aggregate up to **1,000 updates**; batching is not guaranteed.
- Webhook payloads can be up to **3 MB**.
- Retries can produce duplicate notifications, including across subscribed apps for a WABA.
- There is **no API to fetch historical webhook notifications**.

The general [Graph webhooks guide](https://developers.facebook.com/docs/graph-api/webhooks/getting-started) still describes a shorter generic retry window. For this integration, use the more specific WhatsApp contract; do not mix product retry policies.

### 10.2 Consequences for our receiver

Treat delivery as capable of duplication and delay. There is no exactly-once application-processing guarantee. Do not depend on callback arrival order, assume one callback per send, or implement a retry schedule by copying an undocumented fixed interval.

Distinguish three different retries:

| Retry | Initiator | Meaning |
| --- | --- | --- |
| Webhook redelivery | Meta | Retry reporting an event after missing a successful acknowledgment |
| Internal processing retry | OpenPing worker | Retry processing an already accepted inbox event |
| Message-send retry | OpenPing sender | Make another outbound provider send request |

A webhook redelivery must not trigger a duplicate message send. If Meta may have accepted a send but its HTTP response was lost, automatic resend can duplicate delivery and billing.

### 10.3 Early status race

```text
Sender submits message.
Meta accepts it and creates a wamid.
Webhook reaches OpenPing.
Sender has not committed that wamid yet.
```

Retain an unmatched receipt, keyed by provider ID and account context, then reconcile when the send result is stored. OpenPing already has a durable receipt mechanism for this case. Discarding unknown provider IDs would lose legitimate early callbacks.

### 10.4 Deduplication rules

Use more than one layer:

| Layer | Suggested identity | Purpose |
| --- | --- | --- |
| Raw callback | Receiving app/endpoint plus a digest of exact body bytes | Recognize identical HTTP deliveries |
| Incoming message | Account/sender scope plus incoming `wamid` | Avoid duplicate messages and repeated business actions |
| Status event | Account scope, outgoing `wamid`, status, provider timestamp, and relevant event details | Preserve distinct statuses while collapsing repeated events |
| Current-state projection | Message/attempt ID plus conditional update rules | Prevent status regression during concurrent processing |

A raw-body hash alone is insufficient because the same logical event may appear in a different batch. Deduplicating all callbacks by `wamid` alone is also incorrect: one outgoing message can legitimately receive several different status events.

Database uniqueness/conditional updates should enforce durable invariants. A process-local set disappears on restart and is not shared across replicas. Separate idempotency for state storage from idempotency for side effects such as notifications, automation, and analytics publication.

### 10.5 Missing events and reconciliation

Track messages whose confirmation is overdue, alert on receipt gaps, and retain unknown outcomes. The lack of a historical webhook API means recovery depends on our own saved callbacks, available resource APIs, and an explicit reconciliation policy. Resource synchronization can refresh current template/account state; it cannot recreate an arbitrary missing history of message delivery events.

## 11. A durable receiver architecture

This section is a proposed design for OpenPing's future scale requirements.

```mermaid
flowchart LR
    M[Meta] --> E[HTTPS endpoint]
    E --> S[Verify raw-body HMAC]
    S --> I[(Durable webhook inbox)]
    I --> A[Return HTTP 200]
    I --> W[Processing workers]
    W --> P[(Operational message state)]
    W --> O[(Transactional outbox)]
    O --> N[Automation and analytics consumers]
    W --> Q[Quarantine and retry management]
```

### 11.1 Request path

1. Enforce suitable body-size and request-time limits at the trusted ingress.
2. Read the original body and authenticate its HMAC.
3. Identify the configured app context and validate the envelope sufficiently for acceptance.
4. Persist the payload and receipt metadata durably, handling identical deliveries idempotently.
5. Return HTTP 200 after commit or confirmed durable queue acceptance.
6. Process the callback outside the request path.

If durable acceptance fails, return a retryable non-200 response. Returning 200 and scheduling only an in-memory task risks losing events during a crash.

If using PostgreSQL as the inbox, writing the event and making it discoverable to workers in the same transaction avoids a database/broker publication gap. If adding a broker later, use an outbox or another well-defined reliable publication mechanism. The requirement does not itself require Redis, RabbitMQ, Kafka, or ClickHouse.

### 11.2 Suggested inbox information

| Field | Purpose |
| --- | --- |
| Internal event ID | Stable processing reference |
| Receiving app/endpoint ID | Trusted credential and routing context |
| Raw-body digest | Identical-delivery identification and diagnostics |
| Raw body or protected payload reference | Replay and forensic analysis within retention policy |
| Received time | Local observation time |
| Provider event time | Event-specific timestamp, extracted during processing |
| WABA and phone IDs | Scoped routing, when applicable |
| Processing status | Pending, leased/processing, processed, retryable failure, quarantined |
| Attempt count and next attempt time | Controlled retries |
| Lease owner/expiry | Recovery after worker failure |
| Last error and parser/schema version | Diagnosis and reproducible replay |

Retain raw bytes if exact-body replay/signature debugging is required; a JSONB representation alone does not preserve the original byte sequence. Retention and access controls should account for customer message content and other personal data.

### 11.3 Worker behavior

Process all batch elements, route by field and tenant context, and write idempotently. Save durable progress or process the inbox item transactionally so a partial failure cannot silently discard later elements. Use bounded retries and quarantine permanent parser/logic failures for review.

Record new message state and downstream outbox work together where they must agree. This prevents a crash between updating a message and publishing its analytics event from causing silent inconsistencies.

### 11.4 Scale implications for 7 million recipients

Seven million outgoing sends can produce many millions of status updates, plus duplicates and incoming replies. Do not assume seven million callback HTTP requests: payloads may batch updates, individual sends produce different numbers of statuses, and retry traffic changes the volume.

Capacity planning should measure:

- Send rate and the mix of sent/delivered/read/failure events.
- Callback requests per second, batch sizes, bytes per request, and retries.
- Inbox commit latency, worker lag, and database lock contention.
- Storage for event history, projections, indexes, and retained raw payloads.
- Campaign-report query costs and downstream analytics backlog.

Choose acknowledgment latency targets from load tests. This guide does not assert a universal Meta timeout or claim OpenPing has passed a 7-million-recipient test. The [messaging checklist](README.md#6-large-audiences--support-7-million-contacts) tracks the separate audience-preparation work.

## 12. OpenPing code review

### 12.1 Files and current behavior

| Area | Code | Behavior reviewed |
| --- | --- | --- |
| Routes | [`webhooks/route.py`](../../api/modules/webhooks/route.py) | GET and POST `/webhooks/whatsapp` |
| Authentication exception | [`middlewares/auth.py`](../../api/modules/middlewares/auth.py) | Allows the exact webhook path without a session cookie |
| GET verification | [`verify_subscription`](../../api/modules/webhooks/controller.py) | Checks configured token and mode; constant-time comparison; returns raw challenge |
| POST signature | [`verify_signature`](../../api/modules/webhooks/controller.py) | HMAC-SHA256 over raw bytes; compares before JSON processing |
| Dispatch and commit | [`receive_event`](../../api/modules/webhooks/controller.py) | Processes message/template changes in the request and commits before normal acknowledgment |
| Receipt reconciliation | [`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py) | Durable unmatched receipt upsert and conditional recipient updates |
| Receipt schema | [`broadcasts/model.py`](../../api/modules/broadcasts/model.py) | `DeliveryReceipt` stores the latest projected receipt for a provider message ID |
| WABA subscription | [`whatsapp/connection.py`](../../api/modules/whatsapp/connection.py), [`whatsapp/route.py`](../../api/modules/whatsapp/route.py) | Database-managed onboarding subscribes the app using `POST /WABA_ID/subscribed_apps` |
| URL generation | [`whatsapp/route.py`](../../api/modules/whatsapp/route.py) | Uses `PUBLIC_API_URL`, falling back to the request base URL, then appends `/webhooks/whatsapp` |
| Configuration | [`settings.py`](../../api/modules/environment_variable_settings/settings.py) | App secret, verify token, active credentials, public API URL, and Graph version |
| Access logs | [`access_logging.py`](../../api/modules/middlewares/access_logging.py) | Redacts verification/access-token query parameters from Uvicorn access records |

### 12.2 Existing protections

- Signature verification happens before payload parsing and data updates.
- Invalid signatures return 401.
- A missing app secret fails closed outside development, with 503.
- GET tokens are compared as bytes, avoiding errors from non-ASCII input in a string-only constant-time comparison.
- Delivery callbacks are reconciled by WABA and provider message ID.
- Callback and sender persistence coordinate through the receipt row to handle early callbacks and concurrent updates.
- Statuses use the local priority `SENT < FAILED < DELIVERED < READ`, preserving stronger delivery evidence over stale failure/sent reports.
- Multiple entries/changes/statuses are iterated, and delivery processing uses consistent message-ID ordering to reduce lock-order conflicts.
- STOP/START keywords update local opt-out records idempotently.
- Template refetches have a budget of five per callback and a five-second timeout per fetch.

The priority rule is our business projection. Meta does not prescribe that numeric ordering.

### 12.3 Gaps and design questions

| Finding | Implication | Recommended next step |
| --- | --- | --- |
| No durable raw webhook inbox | No complete local replay after a handler bug or unsupported event | Add an inbox and retention policy |
| Domain processing runs before acknowledgment | Database work and up to five sequential template fetches can lengthen requests | Persist first and move slow work to workers |
| `IntegrityError` at final commit is rolled back, then returns 503 | Failed persistence is retryable; duplicate upserts remain idempotent | Monitor redelivery and add durable event retention |
| Signed invalid JSON, non-object bodies, and unsupported envelopes can receive 200 without stored payload | Those callbacks are not available for later investigation/reprocessing | Define durable quarantine/ignore policy |
| Development mode accepts unsigned callbacks if no app secret is configured | An internet-exposed development instance can accept unauthenticated state changes | Configure signatures on public test endpoints; explicitly guard bypass usage |
| GET verifier rejects a missing challenge with 400 | Strict verification confirmed by reliability tests | Preserve the regression check |
| No general incoming message/conversation storage | Ordinary inbound messages are not a complete chat inbox | Define inbound records and sender/contact routing |
| STOP/START actions do not retain incoming message IDs/event order | Storage operations are repeatable, but an old STOP retried after a newer START can reverse preference state | Persist preference event identity/time and define ordering rules |
| Receipt rows store a latest state, not the complete event history/provider timestamps | Limited latency analytics and forensic reconstruction | Add immutable event history with separate timestamps |
| Some status types and template events are ignored | `played` and newer template lifecycle events can require additional behavior | Map supported values explicitly; retain unknown events and reconcile |
| WABA scoping exists for receipt application, while general inbound/template routing is not a full app/WABA/phone authorization layer | Current singleton credential handling needs review before multiple senders/accounts | Define trusted app routing and explicit account/phone validation |
| No comprehensive container/body-size validation in the handler | Some authenticated malformed structures can raise exceptions or consume excess memory | Validate shapes and enforce ingress limits |
| Onboarding subscribes without override parameters | A future WABA override can be cleared on reconnect | Make override configuration explicit and test reconnect behavior |

OpenPing loads one active connection into process-local `settings.meta_*`. Configuration propagation across replicas and multi-app secret selection require deliberate design before scaling to multiple customer connections.

### 12.4 Existing tests and evidence

The repository contains:

- [`test_broadcast_edge_cases.py`](../../api/test_broadcast_edge_cases.py): reordered/duplicate statuses, concurrent updates, early callbacks, invalid signatures, and foreign-WABA receipt handling.
- [`test_broadcasts_api.py`](../../api/test_broadcasts_api.py): signed webhook fixtures, delivery updates, and STOP/START behavior.
- [`test_webhook_logging.py`](../../api/test_webhook_logging.py): token redaction in access logs.
- [`test_whatsapp_connection.py`](../../api/test_whatsapp_connection.py): connection/configuration behavior.
- [18 October broadcast validation](../broadcast/testing-2026-10-18.md): prior live/mocked results and remaining production limitations.

These are reviewed code and previously recorded evidence, not proof that every test passed during this research task. No live WhatsApp messages or subscription changes were made for this guide.

## 13. Lessons from open-source projects

The following projects were reviewed at pinned revisions. Their code is evidence of implementation choices, not an authoritative replacement for Meta's protocol documentation.

### 13.1 Meta's `fbsamples/whatsapp-api-examples`

Reviewed revision: `de70ee908a67026e642aaee3703d20464e2a9466`.

The [signature-validation Flask sample](https://github.com/fbsamples/whatsapp-api-examples/blob/de70ee908a67026e642aaee3703d20464e2a9466/signature-validation-with-webhooks-payloads/app.py) illustrates extracting the signature and calculating an HMAC from the request body.

It also has material defects at this revision:

- One `TOKEN` variable is used for both GET verification and HMAC calculation, obscuring the different credentials.
- A 403 return is outside the signature-mismatch condition, so the POST handler returns before its later processing logic.
- The later payload code handles a Page/feed/comment flow rather than a WhatsApp business-account callback.
- Signature-header parsing and comparison lack the validation/constant-time handling expected for a production receiver.

Use the official endpoint specification to establish the contract, and independently test sample code before adapting it. Publisher identity alone does not make an example production-ready.

### 13.2 Chatwoot

Reviewed revision: `61c9ef44af538507f3ce242981ce640d4a9ef0cc`.

Files reviewed:

- [WhatsApp webhook controller](https://github.com/chatwoot/chatwoot/blob/61c9ef44af538507f3ce242981ce640d4a9ef0cc/app/controllers/webhooks/whatsapp_controller.rb)
- [Meta token/signature concern](https://github.com/chatwoot/chatwoot/blob/61c9ef44af538507f3ce242981ce640d4a9ef0cc/app/controllers/concerns/meta_token_verify_concern.rb)
- [WhatsApp events job](https://github.com/chatwoot/chatwoot/blob/61c9ef44af538507f3ce242981ce640d4a9ef0cc/app/jobs/webhooks/whatsapp_events_job.rb)

Chatwoot verifies raw-body HMACs with a secure comparison when verification is required, resolves channel/app-secret context, enqueues an events job, and acknowledges promptly. Its worker includes per-inbox/contact serialization for concurrent incoming media messages.

Lessons for OpenPing: separate receipt from processing, route to the correct business sender, and reason about concurrency beyond campaign sending. The reviewed controller has conditional signature requirements for particular provider/configuration modes, so do not summarize it as universally enforcing signatures. Its incoming-conversation mutex is not evidence that it implements our per-number campaign exclusivity requirement. Queue durability and delivery guarantees need their own deployment/configuration review.

### 13.3 PyWa

Reviewed revision: `108c8ff70f696031e1d190d2672cd3fb97f4776c`.

Files reviewed:

- [Server and dispatch](https://github.com/david-lev/pywa/blob/108c8ff70f696031e1d190d2672cd3fb97f4776c/pywa/server.py)
- [HMAC utility](https://github.com/david-lev/pywa/blob/108c8ff70f696031e1d190d2672cd3fb97f4776c/pywa/utils.py)

PyWa separates challenge handling, raw-body signature validation, payload parsing, duplicate filtering, account/phone filtering, and typed dispatch. Its HMAC utility uses a constant-time comparison.

Its duplicate cache in the reviewed server is bounded and process-local. It is useful inside one process, but cannot establish durable deduplication across restarts or replicas. The server can disable validation when an app secret is missing, with a warning. OpenPing should choose explicit production enforcement rather than inherit permissive setup behavior from a library.

## 14. Production configuration

### 14.1 Endpoint and proxy requirements

- Use a stable public HTTPS hostname and a valid trusted certificate. Meta does not support self-signed certificates for the callback.
- Route GET and POST on the exact callback path to the API.
- Preserve query parameters, the signature header, and POST body bytes.
- Keep the endpoint outside browser-login, CSRF, CAPTCHA, and interactive access-gateway flows. Authenticate POSTs with the provider signature.
- Set body-size limits to accommodate Meta's documented 3 MB payloads, accounting for the ingress product's MB/MiB interpretation. Do not leave the endpoint unbounded.
- Apply suitable connection/request limits and monitor rejection rates; distinguish overload from invalid traffic.
- Configure trusted proxy handling and a fixed public origin so generated URLs do not depend on untrusted forwarding headers.
- Protect verification tokens, signatures, and message bodies in logs and observability systems.

An internal API may run HTTP behind a trusted TLS-terminating load balancer. The public connection Meta sees must satisfy its HTTPS requirements.

### 14.2 OpenPing's public path

The FastAPI route is `/webhooks/whatsapp`. The development frontend's [`vite.config.ts`](../../frontend/vite.config.ts) proxies `/api/...` to the API and removes `/api`.

Therefore the dashboard callback must match the actual ingress route:

| Deployment routing | Example callback |
| --- | --- |
| Public API hostname routes directly to FastAPI | `https://api.example.com/webhooks/whatsapp` |
| Public site routes `/api` through a proxy that strips the prefix | `https://app.example.com/api/webhooks/whatsapp` |

`PUBLIC_API_URL` is used to generate the displayed URL. If the public API is exposed under a prefix, include the correct public base/prefix and confirm the proxy's rewrite behavior. Setting this value does not create DNS, certificates, or proxy routes.

### 14.3 mTLS and IP controls

Meta supports mutual TLS for webhooks. Its [Graph setup guide](https://developers.facebook.com/docs/graph-api/webhooks/getting-started#mtls-for-webhooks) describes trusting the current Meta outbound CA and verifying the client certificate identity, including the documented `client.webhooks.fbclientcerts.com` common name.

The guide currently names a Meta-owned CA certificate, `meta-outbound-api-ca-2025-12.pem`, replacing an older certificate. Treat certificate names, expiry, and trust configuration as operational data to recheck before deployment. Configure verification at the real TLS terminator; trust forwarded certificate headers only from that terminator. Merely receiving a header that claims a certificate identity proves nothing.

The WhatsApp endpoint guide states that mTLS enablement is app-level, not independently configurable per WABA/phone. Keep HMAC verification as the application integrity check. Meta also warns that its server IP ranges can change; a copied static allowlist is not a replacement for authenticated requests.

### 14.4 Deployment and migration sequence

1. Deploy the handler and secrets to every receiving replica.
2. Verify DNS, TLS, routing, and body/header preservation externally.
3. Configure and verify the callback using the expected token.
4. Enable fields and inspect the correct WABA's subscribed app IDs.
5. Inspect app/WABA/phone overrides before changing any existing callback.
6. Use a controlled test account/recipient to verify both inbound messages and outbound status events.
7. Confirm acknowledgment latency, persistence, deduplication, and alerting.
8. Keep the previous endpoint/inbox available during a planned cutover as appropriate; validate where retries arrive rather than assuming they migrate automatically.

Do not send a large campaign to establish webhook correctness. A small controlled test covers protocol wiring; a separate isolated load test establishes capacity.

### 14.5 Metrics and alerts

Track requests by outcome, signature failures, missing-secret failures, request size, acknowledgment latency, inbox commits/failures, oldest pending event, worker processing lag, retries, quarantine count, duplicates, unmatched provider IDs, and message confirmation age.

Measure event time, received time, and processed time separately. A spike in old provider timestamps can indicate delayed delivery or replay, while growing received-to-processed time indicates our own backlog.

## 15. Testing and failure injection

### 15.1 Verification test

Against an endpoint intended for this test, using its configured token:

```bash
curl --get "${CALLBACK_URL}" \
  --data-urlencode "hub.mode=subscribe" \
  --data-urlencode "hub.verify_token=${WEBHOOK_VERIFY_TOKEN}" \
  --data-urlencode "hub.challenge=123456789"
```

Expect status 200 and exactly `123456789`. Repeat with a wrong token and expect rejection. Keep secrets out of shared terminal logs.

### 15.2 Generate and post a signed fixture

Save a synthetic callback as `payload.json`, then run this original standard-library example against an isolated receiver. It posts bytes only; it makes no outbound WhatsApp send call. The receiver can still perform its own application side effects, so choose the test environment accordingly.

```python
import hashlib
import hmac
import os
from pathlib import Path
from urllib.request import Request, urlopen

raw = Path("payload.json").read_bytes()
secret = os.environ["META_APP_SECRET"].encode("utf-8")
signature = hmac.new(secret, raw, hashlib.sha256).hexdigest()
request = Request(
    os.environ["CALLBACK_URL"],
    data=raw,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "X-Hub-Signature-256": f"sha256={signature}",
    },
)
with urlopen(request, timeout=10) as response:
    print(response.status, response.read().decode("utf-8"))
```

Use fake fixture IDs in an isolated database. Do not post fabricated delivery receipts for real production provider IDs.

### 15.3 Test matrix

| Case | Expected result |
| --- | --- |
| Correct GET mode/token/challenge | Exact challenge, HTTP 200 |
| Wrong token, wrong mode, missing challenge | Rejected according to the defined handshake policy |
| Missing/invalid POST signature | Rejected before domain changes |
| Correct signature, then body changed by one byte | Rejected |
| Unicode, whitespace, newline, and escaped JSON cases | Verification uses exact bytes |
| Malformed/oversized header and non-hex digest | Predictable rejection; no server exception |
| Missing app secret in production | Fail closed and alert |
| Multiple entries, changes, messages, and statuses | Every applicable element processed |
| Valid duplicate raw body | Acknowledged; no repeated message/business action |
| Same logical event in a different batch | Semantic deduplication still works |
| `read` before `sent` or `delivered` | No regression; delivery can be inferred |
| Concurrent status updates | State remains consistent |
| Callback before outgoing provider ID commit | Receipt retained and reconciled later |
| Same provider ID with wrong account context | No cross-account mutation |
| Different phone IDs under one WABA | Correct sender/conversation association |
| Unknown field/type/status | Retained/quarantined according to policy |
| Temporary inbox write failure | Non-200; eventual retry can be accepted |
| Crash after durable insert but before acknowledgment | Redelivery does not duplicate processing |
| Crash after acknowledgment before worker completion | Inbox recovery resumes work |
| Failure partway through a batch | No silent loss of unprocessed elements |
| Old STOP followed by START, then replay old STOP | Latest valid preference remains correct |
| Proxy rewrite, frontend fallback, trailing slash | Exact intended route receives GET and POST |
| Near-limit body and maximum update batch | Bounded memory and acceptable acknowledgment latency |
| WABA override plus template update | Messages go to the override; template event reaches default callback |
| Reconnect while WABA override exists | Routing changes are explicit and verified |

Run database-backed suites against a separate test database with provider calls stubbed. Dashboard tests and a small live end-to-end check complement these tests; neither replaces crash/replay/concurrency tests.

## 16. Troubleshooting

| Symptom | Check first |
| --- | --- |
| Callback cannot be verified | Public TLS, path routing, GET parameters, token, raw challenge response, redirects |
| Verification succeeds but no real callbacks | `messages` field, expected app in WABA subscriptions, sender/WABA identity, app mode, permissions, overrides |
| Dashboard test succeeds but live incoming messages do not arrive | Real asset onboarding/subscription chain; a test payload does not prove the whole chain |
| Every POST has an invalid signature | Correct app secret and app context; exact raw body; proxy/middleware transformation; expected signature prefix |
| Only one sender appears to work | Phone/WABA overrides, phone ID routing, different app credentials, stale replica settings |
| Status callback is accepted but recipient unchanged | Provider ID association, WABA scope, early receipt storage, stronger existing state, transaction errors |
| Unexpected duplicates | Meta retries, several apps subscribed, processing after acknowledgment failure, non-durable deduplication |
| Template callbacks disappear after message override | Template fields still use the app default callback |
| Signature is valid but parsing fails | Persist the original payload, inspect its field/version/shape, fix and replay from our inbox |
| Campaign is completed but delivery remains pending | Worker completion reports processing; provider receipts report delivery |
| Messages show READ without DELIVERED callback | Documented optimization; read implies delivered |
| Callback backlog grows during campaigns | Inbox/worker throughput, database indexes and locks, synchronous provider calls, analytics/reporting load |
| Old events cannot be recovered from Meta | Historical webhook fetching is unavailable; use retained local data and explicit reconciliation |

App mode is relevant: Meta's overview says some webhooks are not delivered in development mode. Inspect the applicable product/app configuration rather than assuming that every field follows a single universal test-mode rule.

## 17. Decisions and implementation checklist

- [ ] Record the production callback URL, receiving app ID, WABA IDs, phone IDs, field subscriptions, and Graph/webhook versions.
- [ ] Define who manages callback subscriptions and how changes are audited.
- [ ] Make signature verification mandatory for public production and public test receivers.
- [ ] Define secret provisioning, replica propagation, and rotation.
- [ ] Add durable callback acceptance, retry/quarantine behavior, and retention.
- [ ] Define account/sender authorization and incoming contact/conversation association.
- [ ] Preserve provider event time, receipt time, attempt IDs, and immutable delivery history.
- [ ] Ensure idempotency covers both database state and downstream business actions.
- [ ] Handle early receipts, out-of-order callbacks, and ambiguous send responses.
- [ ] Add lifecycle/preference event ordering and unsupported-field reconciliation.
- [ ] Review template event mappings against the selected API version.
- [ ] Move slow processing/refetches out of the acknowledgment path.
- [x] Replace broad integrity-error acknowledgment with a retryable 503 response after rollback. See the [reliability report](webhook-reliability.md).
- [ ] Establish a stable HTTPS endpoint and verify proxy, body-size, and log-redaction settings.
- [ ] Run the protocol, crash/replay, multi-sender, and concurrency tests above.
- [ ] Load-test callback ingestion separately from audience preparation and message sending.
- [ ] Record measured capacity and operational recovery procedures before high-volume deployment.

## 18. Sources and research limitations

### 18.1 Official Meta documentation read

The following official pages were retrieved and reviewed directly during research:

| Source | Main contribution |
| --- | --- |
| [WhatsApp webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview) | Permissions, field inventory, payload limit, seven-day delivery retries, troubleshooting |
| [Create a webhook endpoint](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/create-webhook-endpoint) | HTTPS, GET verification, HMAC POST verification, batching, acknowledgment, no historical webhook API |
| [Managing webhooks](https://developers.facebook.com/documentation/business-messaging/whatsapp/solution-providers/manage-webhooks) | Subscribe each WABA, inspect/remove subscriptions, partner context |
| [WABA Subscribed Apps API](https://developers.facebook.com/documentation/business-messaging/whatsapp/reference/whatsapp-business-account/subscribed-apps-api) | WABA subscription operations and response shapes |
| [Webhook overrides](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override) | Phone/WABA/app precedence, supported fields, setting/inspecting/removing overrides |
| [Messages webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) | Incoming versus outgoing envelopes and error locations |
| [Status webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) | Status meanings, read-implies-delivered behavior, optional fields and version differences |
| [Error webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/errors) | System/app/account error payloads |
| [Template status update reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_status_update) | Template event vocabulary and event-specific details |
| [Graph API webhook setup](https://developers.facebook.com/docs/graph-api/webhooks/getting-started/) | Shared webhook mechanics and current mTLS configuration |
| [Graph API subscriptions edge](https://developers.facebook.com/docs/graph-api/webhooks/subscriptions-edge) | App-level callback/object/field management |
| [Cloud API overview](https://developers.facebook.com/docs/whatsapp/cloud-api/overview) | Relationship between message sends, business phone numbers, and webhook status reporting |

The [Meta Postman collection](https://www.postman.com/meta/whatsapp-business-platform/folder/ozgs3jn/webhook-subscriptions) was also checked for subscription authentication guidance. Its dynamically rendered content was only partially readable through the research interface, so the direct Meta references above are the main API sources.

### 18.2 Open-source review

Pinned source links and findings are in section 13. The reviewed projects were Meta's `whatsapp-api-examples`, Chatwoot, and PyWa. This was a targeted static review of webhook-related files, not a full security audit, deployment review, or execution of those projects.

### 18.3 Access and verification notes

Web searches were used to discover documentation and implementations. Direct Google Search was attempted, but the available interface returned an access/redirect page rather than readable results; this guide does not claim that Google results were successfully reviewed. Meta pages initially returned HTTP 429 through the browsing interface. Direct HTTP retrieval subsequently succeeded, including official Markdown content for the WhatsApp pages and readable HTML for the Graph guides.

The guide focuses on the cited material and uses original explanations/examples. It does not claim to reproduce all Meta documentation or cover every specialized product feature. Dashboard labels, fields, certificates, API versions, and eligibility rules can change. Recheck the relevant official reference when implementing or upgrading.

OpenPing findings come from static repository inspection. The research did not change Meta subscriptions, deploy an endpoint, send WhatsApp messages, or establish production/load-test readiness.

Document validation checked local file links and section anchors, JSON examples, Python syntax, and Bash syntax. The standalone signature validator was exercised with valid signatures, Unicode bodies, altered bytes, wrong secrets, and missing/malformed headers. Downloaded open-source files were compared with the pinned revisions. These checks validate the guide's examples; the application's database-backed integration suites were not rerun for this documentation task.
