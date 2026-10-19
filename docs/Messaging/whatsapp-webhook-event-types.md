# WhatsApp webhook event types: catalog and OpenPing coverage

Research date: **19 October 2026**. Product: **Meta WhatsApp Business Platform Cloud API**.

This guide identifies the published webhook families, incoming message types, delivery statuses, template events, and operational events relevant to OpenPing. It explains what each means, where to find it in a payload, and what the application should do with it.

For endpoint verification, subscriptions, signatures, and deployment, read the companion [webhook integration guide](whatsapp-webhooks.md). This document focuses on the **contents and meaning of events**.

**Scope of “all”:** the inventory covers all 19 fields in the retrieved Meta webhook overview, every message-reference category in the retrieved official index, and additional fields identified in the official Groups, Calling, Standby, and callback-override documentation. Field availability depends on permissions, app configuration, API version, region, and feature eligibility. Meta's catalogs are not perfectly synchronized; this is a dated research inventory, not a promise of a permanently exhaustive API enum.

## Contents

1. [Understand the different event discriminators](#1-understand-the-different-event-discriminators)
2. [Complete overview field inventory](#2-complete-overview-field-inventory)
3. [Incoming message types](#3-incoming-message-types)
4. [Delivery status events](#4-delivery-status-events)
5. [Error events and error locations](#5-error-events-and-error-locations)
6. [Template events](#6-template-events)
7. [Account, capability, phone, and security events](#7-account-capability-phone-and-security-events)
8. [Marketing preferences, commerce, and partner events](#8-marketing-preferences-commerce-and-partner-events)
9. [Business-app coexistence and synchronization](#9-business-app-coexistence-and-synchronization)
10. [Feature-specific events beyond the overview](#10-feature-specific-events-beyond-the-overview)
11. [Representative payload examples](#11-representative-payload-examples)
12. [Recommended classification and storage](#12-recommended-classification-and-storage)
13. [OpenPing implementation coverage and gaps](#13-openping-implementation-coverage-and-gaps)
14. [Test and implementation checklist](#14-test-and-implementation-checklist)
15. [Sources, ambiguities, and verification limits](#15-sources-ambiguities-and-verification-limits)

## 1. Understand the different event discriminators

“Event type” can refer to several different levels. Confusing them produces incorrect subscriptions and parsers.

| Level | Example | Meaning |
| --- | --- | --- |
| Webhook object | `object="whatsapp_business_account"` | The product object whose changes are being reported |
| Subscription field | `entry[].changes[].field="messages"` | The family subscribed to in the app dashboard |
| Payload collection | `value.messages[]`, `value.statuses[]`, `value.errors[]` | Different event contents within that family |
| Incoming message type | `messages[].type="image"` | What the customer sent |
| Interactive subtype | `messages[].interactive.type="button_reply"` | Which interactive response schema to parse |
| Delivery status | `statuses[].status="delivered"` | What happened to an outgoing message |
| Lifecycle event | `value.event="APPROVED"` | A template/account/security-specific transition |
| Other domain discriminator | `value.decision`, `value.user_preferences[].value`, `value.groups[].type` | A field-specific outcome or action |

**Subscribe to `messages` to receive both incoming messages and outgoing message statuses.** `sent`, `delivered`, `read`, and `failed` are not separate subscription fields. Likewise, `STOP` is text OpenPing interprets; it is not a Meta webhook subscription field.

Sources: [messages reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages), [overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview).

### 1.1 The standard message envelope

```text
object
entry[]
  id
  time                         optional, field-specific
  changes[]
    field
    value
      messaging_product        where applicable
      metadata.phone_number_id where applicable
      messages[]               incoming content
      statuses[]               outgoing delivery information
      errors[]                 system/app/account problems
```

Process every array element. Do not assume only `entry[0]`, `changes[0]`, or `messages[0]` matters. Do not assume a single collection exhausts everything that needs processing.

For ordinary message events, `entry.id` is the WABA ID. Some account/partner events instead identify a business portfolio in `entry.id` and carry the WABA in `value.waba_info.waba_id`. Template/account events also may not have `metadata`. Parse the selected field's schema rather than forcing all events into a message-shaped model.

## 2. Complete overview field inventory

The [official overview's field table](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview#fields) lists the following 19 fields. Each row links to its dedicated reference. “Suggested use” is an OpenPing engineering recommendation, not an assertion that the handler exists.

| Subscription field | What it reports | Suggested use |
| --- | --- | --- |
| [`messages`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) | Incoming messages, outgoing statuses, and message-related errors | Core messaging and delivery tracking |
| [`message_template_status_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_status_update) | Template review/lifecycle events | Maintain sendability and explain failures |
| [`message_template_quality_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_quality_update) | Template quality score changes | Surface quality warnings |
| [`message_template_components_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_components_update) | Edited template content/components | Refresh stored template definitions |
| [`template_category_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/template_category_update) | Upcoming and completed template recategorization | Track effective category and scheduled changes |
| [`user_preferences`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/user_preferences) | A user stops or resumes marketing messages | Update provider preference state |
| [`account_alerts`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_alerts) | Capability eligibility, Official Business Account, or profile alerts | Notify operators and retain alert history |
| [`account_review_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_review_update) | WABA review outcome | Account readiness and onboarding |
| [`account_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_update) | Account/partner/permission/policy/pricing lifecycle | Sender availability and account administration |
| [`business_capability_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/business_capability_update) | Account/portfolio capability limits change | Refresh operational limits |
| [`phone_number_name_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/phone_number_name_update) | Display-name review outcome | Sender profile state |
| [`phone_number_quality_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/phone_number_quality_update) | Phone throughput/limit-related events | Sender throughput monitoring |
| [`security`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/security) | PIN/two-step-verification changes | Security audit and operator alerts |
| [`history`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/history) | Business-app history synchronization | Import eligible coexistence history |
| [`smb_app_state_sync`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/smb_app_state_sync) | Business-app contact synchronization | Upsert/remove synchronized address-book state |
| [`smb_message_echoes`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/smb_message_echoes) | Messages sent, edited, or revoked through the Business app/linked devices | Reconcile externally sent messages |
| [`automatic_events`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/automatic_events) | Detected lead/purchase events in eligible ad-originated chats | Conversion analytics where enabled |
| [`payment_configuration_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/payment_configuration_update) | Payments gateway/configuration changes | Payments operational state |
| [`partner_solutions`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/partner_solutions) | Multi-partner solution lifecycle | Partner integration administration |

The additional feature fields in section 10 are documented outside this overview table. Subscribing to everything does not implement the corresponding product behavior. Select fields for which the application has a defined processing or retention policy.

## 3. Incoming message types

### 3.1 Ordinary incoming types

All rows below are inside `field="messages"`, usually at `value.messages[]`.

| `messages[].type` | Important content | Interpretation and recommended handling |
| --- | --- | --- |
| [`text`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/text) | `text.body`; optional context/referral | Store text, associate with the receiving sender/contact, then run applicable automation |
| [`image`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/image) | `image.id`, MIME/hash metadata, optional caption | Record media reference and process attachments separately |
| [`audio`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/audio) | `audio.id`, MIME/hash metadata, possible voice indicator | Distinguish a voice recording from other audio when provided |
| [`video`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/video) | `video.id`, media metadata, optional caption | Preserve attachment and caption |
| [`document`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/document) | `document.id`, optional filename/caption, media metadata | Record document metadata and fetch asynchronously |
| [`sticker`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/sticker) | `sticker.id`, media metadata, possible animation flag | Store sticker information without assuming a text body |
| [`location`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/location) | Coordinates and optional place/address details | Store structured location with appropriate access controls |
| [`contacts`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/contacts) | `messages[].contacts[]` | One message can share several contact cards; this is distinct from sender-profile `value.contacts[]` |
| [`button`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/button) | `button.text`, `button.payload`, `context.id` | A template quick-reply button was tapped; preserve machine payload and label |
| [`interactive`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/interactive) | `interactive.type` and subtype object | Dispatch again by subtype, described below |
| [`reaction`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/reaction) | `reaction.message_id`, optional `reaction.emoji` | Apply/remove a reaction to an existing message |
| [`order`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/order) | Catalog ID, product items, optional text | Store the customer's order payload; it is not payment confirmation |
| [`system`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/system) | `system.type`, identity-change details | Process identity/lifecycle information; do not require a sender contacts array |
| [`unsupported`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/unsupported) | `errors[]`, possibly `unsupported.type` | Retain what was received and record why content is unavailable |

Media properties vary by type and feature/version. The payload supplies references/metadata, not necessarily the attachment bytes. Keep attachment retrieval bounded and outside the immediate acknowledgment path.

### 3.2 Interactive subtypes

| `interactive.type` | Content | Meaning |
| --- | --- | --- |
| `button_reply` | `button_reply.id`, `title` | User selected an interactive reply button |
| `list_reply` | `list_reply.id`, `title`, optional description | User selected a list row |
| `nfm_reply` | `nfm_reply.response_json` and response metadata | Flow/form submission; decode the embedded JSON string and validate against the expected workflow |
| `call_permission_reply` | Response, expiry, source | Calling permission decision; separate from marketing consent |

The first two are documented in the [interactive reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/interactive). Meta's [WhatsApp Flows sample](https://github.com/WhatsApp/WhatsApp-Flows-Tools/blob/main/articles/creating-surveys/main.py) demonstrates `nfm_reply.response_json`. The [Calling reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/reference#user-calling-permission-request-webhook) documents permission replies.

A template quick reply has `type="button"`; an interactive reply button has `type="interactive"` and `interactive.type="button_reply"`. Handle both explicitly. Prefer stable payload/button/row IDs for business routing, while retaining visible labels for display and audit.

Flow data exchange is a separate encrypted request/response integration. A Flow completion message in `messages[]` is not the same endpoint contract as a Flow data-exchange request.

### 3.3 Reactions, replies, forwarding, and ad referrals

- A [reaction removal](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/reaction) can omit `reaction.emoji`. Treat the omission as removal, not malformed text.
- `context.id` can identify the message being replied to or the template/interactive message that produced the response. Keep this relationship.
- Forwarded/frequently-forwarded information is metadata on a message, not a new subscription field.
- Click-to-WhatsApp referral information can include ad/source identifiers such as `ctwa_clid`. Preserve attribution separately from message content.
- A catalog inquiry can still be `type="text"` with product context. Do not classify every catalog-related message as `order`.

See the [text](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/text) and [image](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/image) references for context/referral variants.

### 3.4 System identity events

The [system reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/system) documents `system.type="user_changed_number"` and a new user identity in `system.wa_id`. It explicitly notes that these messages lack the usual `contacts` array.

Recommended handling: retain the original event, link old/new identities only within the correct account scope, and preserve historical message identity. Do not overwrite unrelated contacts based on a global phone-number match.

Provider IDs and customer phone numbers are not always interchangeable. The [Calling reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/reference) additionally documents business-scoped user identifiers and cases where a customer's phone number is omitted. Retain identifiers as strings; do not blindly strip every identity to digits.

### 3.5 Edits and revocations: availability matters

| Documented type | Expected structure when applicable | Research-time limitation |
| --- | --- | --- |
| [`edit`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/edit) | `edit.original_message_id`, nested replacement `edit.message` | Meta currently warns that edits are temporarily unsupported and arrive as unsupported-message callbacks; the reference also limits edit support to coexistence |
| [`revoke`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/revoke) | `revoke.original_message_id` | The reference limits these callbacks to Business-app coexistence |

Do not promise universal edit/delete synchronization. Build parsers to retain unsupported notifications and recheck the live feature documentation before enabling behavior.

If an edit/revoke is processed, the event's own `id` identifies the mutation event; `original_message_id` identifies the affected message. Keep both. Mutation events can arrive before the original has been imported or processed.

### 3.6 Group messages are a context, not a generic `type="group"`

The [group message reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/group) adds group context such as `group_id` to messages. The content type can still be text or media. Account for the group and participant when identifying conversations. Group metadata events use separate fields described in section 10.

## 4. Delivery status events

### 4.1 The core four statuses

These arrive at `value.statuses[]` under `field="messages"`.

| `status` | What the provider is reporting | Consequence for OpenPing |
| --- | --- | --- |
| `sent` | Sent from Meta's servers | Delivery remains unconfirmed |
| `delivered` | Reached the user's device | Confirm delivery |
| `read` | Displayed in the user's open WhatsApp chat | Confirm read and infer delivery |
| `failed` | Sending or delivery failed | Associate error details with that send attempt |

The [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status) also documents `played` for the first playback of a voice message. Store it as playback evidence if supporting that feature; do not automatically add it to a text-message status ranking.

### 4.2 Acceptance is separate

An outgoing API response returning a `wamid` means acceptance for processing. It does not prove delivery. OpenPing currently stores accepted sends as local `SENT`, while later callbacks add delivery/read evidence.

Similarly, campaign/worker `COMPLETED` means its processing ended. It does not mean that all messages were delivered, read, or even accepted successfully.

### 4.3 Statuses can skip steps or arrive out of order

Meta documents a case where `read` is sent without a separate `delivered` callback because both happened together. Do not require one callback per stage. Preserve confirmed delivery/read against late lower-level events.

Recommended inclusive reporting:

```text
Delivered recipients = recipients with DELIVERED or READ evidence
Read recipients      = recipients with READ evidence
```

Mutually exclusive current-state counts can also be useful, but label them differently. Do not add an inclusive delivered count and an inclusive read count as though they describe disjoint populations.

### 4.4 Information to retain

At minimum: account/sender context, provider message ID, status value, provider timestamp, recipient identity, errors, local received/processed timestamps, and the associated internal send attempt.

Optional fields include `pricing`, `conversation`, `biz_opaque_callback_data`, and group/participant information. Availability is version- and event-dependent. `biz_opaque_callback_data` is correlation data, not a provider idempotency key.

One failed recipient might later be retried with another `wamid`. Preserve both attempt histories. A callback about the older attempt must not blindly overwrite the newer attempt's result.

## 5. Error events and error locations

The [messages overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages#errors) distinguishes three locations:

| Location relative to `value` | Interpretation | Recommended handling |
| --- | --- | --- |
| `errors[]` | System/app/account error | Record operational fault; no individual message ID may be available |
| `messages[].errors[]` | Incoming-message error | Retain the message stub and availability/type details |
| `statuses[].errors[]` | Failed outgoing send/delivery | Record attempt failure and classify retry policy |

See the dedicated [error reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/errors). Record all errors, not only the first element. Preserve numeric code, title/message, details, and any diagnostic reference.

### 5.1 Unsupported or unavailable incoming messages

The [unsupported-message reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/unsupported) documents:

- `131051`: unsupported message type.
- `131060`: message currently unavailable, including some coexistence/onboarding cases.

`type="unsupported"` may identify the original type through `unsupported.type`, including edits, polls, group invitations, or other unsupported content. A value appearing inside `unsupported.type` does **not** mean OpenPing can receive and process it as a fully supported ordinary type.

### 5.2 Delivery errors and send retry policy

Retry policy must distinguish definitive refusal from uncertain network/provider responses. A timeout might mean Meta accepted the message and the response was lost. Webhook redelivery is also different from repeating the outgoing send.

Recommended behavior: retain the error/event, associate it with the attempt, then apply an explicit error-code policy. Do not automatically resend every `failed` event or treat every incoming unsupported event as an outgoing failure.

## 6. Template events

### 6.1 Template status/lifecycle

Field: `message_template_status_update`. Main discriminator: `value.event`.

The [dedicated reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_status_update) currently documents these event values:

| Event | Meaning or required distinction |
| --- | --- |
| `APPROVED` | Approved for sending |
| `REJECTED` | Review rejected; retain rejection information |
| `PENDING` | Under review |
| `PAUSED` | Paused; do not send until the appropriate recovery/reconciliation |
| `DISABLED` | Disabled; block new use |
| `FLAGGED` | Warning about negative feedback; not automatically the same as disabled |
| `REINSTATED` | Restored after flag/disable; refresh current sendability |
| `IN_APPEAL` | Appeal in progress |
| `LIMIT_EXCEEDED` | Template-limit-related event |
| `LOCKED` | Edit lock; separate editing restrictions from sendability |
| `PENDING_DELETION` | Pending-deletion state/event |
| `DELETED` | Deleted |
| `ARCHIVED` | Archived due to inactivity; requires lifecycle handling |
| `UNARCHIVED` | Restored to its previous state; do not assume every case restores to approved |

Retain template ID/name/language, WABA scope, event time, reason, and applicable `disable_info`, `other_info`, or `rejection_info`. Event vocabulary and local template status vocabulary are not interchangeable.

Recommended reaction: update the supported projection, notify affected campaign operators, and reconcile ambiguous/unknown transitions with the template resource API. Avoid letting a late callback incorrectly restore an unusable template.

### 6.2 Template quality

Field: `message_template_quality_update`. The [quality reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_quality_update) defines `previous_quality_score` and `new_quality_score` with values:

- `GREEN`: high quality.
- `YELLOW`: medium quality.
- `RED`: low quality.
- `UNKNOWN`: pending/unknown quality.

Quality is a separate property from approval/sendability. Keep its history for operator alerts and analysis; do not simply copy a quality value into the template status column.

### 6.3 Template component changes

Field: `message_template_components_update`. A template was edited. The [component reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/message_template_components_update) describes flattened content such as `message_template_element`, title/footer, and button data rather than promising a complete template definition.

Recommended handling: enqueue an authenticated refetch of the current template, map through the same parser used by synchronization, and preserve the original event for audit. OpenPing already refetches components with a per-callback budget and timeout, but performs that work inside the webhook request.

### 6.4 Upcoming versus completed category changes

Field: `template_category_update`. The [category reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/template_category_update) has two different forms:

| Form | Important keys | Interpretation |
| --- | --- | --- |
| Upcoming recategorization | `correct_category`, `new_category`, `category_update_timestamp` | `new_category` is the **current** category in this form; `correct_category` is the scheduled future category |
| Completed recategorization | `previous_category`, `new_category` | `new_category` is the effective category after the change |

This naming is easy to misread. Keep effective category, proposed category, and effective time separate. Do not apply the future category early. Refresh current resource state when processing delayed or contradictory events.

Categories include `MARKETING`, `UTILITY`, and `AUTHENTICATION`. Category affects message behavior and reporting, so store the category used at send time as well as current template state.

## 7. Account, capability, phone, and security events

### 7.1 `account_alerts`

The [alert reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_alerts) includes:

- `INCREASED_CAPABILITIES_ELIGIBILITY_DEFERRED`
- `INCREASED_CAPABILITIES_ELIGIBILITY_FAILED`
- `INCREASED_CAPABILITIES_ELIGIBILITY_NEED_MORE_INFO`
- `OBA_APPROVED`
- `OBA_REJECTED`
- `PROFILE_PICTURE_LOST`

Inspect `entity_type`, `entity_id`, and `alert_info` including type, severity, status, and description. The subject can be a portfolio, phone, or profile-related entity. Retain alerts and route actionable ones to operators; do not turn every alert into a campaign failure.

### 7.2 `account_review_update`

The [review reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_review_update) uses `value.decision`: `APPROVED`, `REJECTED`, `PENDING`, or `DEFERRED`. This describes WABA review, not template review or an outgoing message's delivery state.

Use it for account readiness and onboarding state. Reconcile operational access before permitting sends after a readiness change.

### 7.3 `account_update`

The [account reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/account_update) currently documents the following `value.event` values:

| Events | Operational meaning |
| --- | --- |
| `ACCOUNT_DELETED` | WABA deletion |
| `ACCOUNT_RESTRICTION`, `ACCOUNT_VIOLATION`, `DISABLED_UPDATE` | Restriction, policy violation, or disablement information |
| `ACCOUNT_OFFBOARDED`, `ACCOUNT_RECONNECTED` | Device/reregistration-related offboarding or reconnection |
| `PARTNER_ADDED`, `PARTNER_REMOVED` | Business assets shared/unshared with a partner; removal may include disconnection details |
| `PARTNER_APP_INSTALLED`, `PARTNER_APP_UNINSTALLED` | App permission installation/removal |
| `PARTNER_CLIENT_CERTIFICATION_STATUS_UPDATE` | Partner-led verification submission result |
| `AD_ACCOUNT_LINKED` | Marketing integration gains linked ad-account context |
| `MM_LITE_TERMS_SIGNED` | Marketing Messages terms accepted |
| `AUTH_INTL_PRICE_ELIGIBILITY_UPDATE` | Authentication-international pricing eligibility change |
| `BUSINESS_PRIMARY_LOCATION_COUNTRY_UPDATE` | Business primary location set/updated |
| `VOLUME_BASED_PRICING_TIER_UPDATE` | Pricing tier change |

Keep event-specific objects such as `restriction_info`, `violation_info`, `ban_info`, `waba_info`, `disconnection_info`, and `volume_tier_info`. A restriction can target messaging, calling, phone-number actions, or template capabilities; process the affected capability rather than assuming every restriction disables the whole service.

Recommended handling: stop dispatch where access is actually revoked, surface the reason, and reconcile credentials/assets before resuming. An `ACCOUNT_RECONNECTED` notification alone should not bypass normal authorization/configuration checks.

### 7.4 `business_capability_update`

The [capability reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/business_capability_update) reports changes to account/portfolio limits, with fields such as `max_daily_conversations_per_business`, `max_phone_numbers_per_business`, and `max_phone_numbers_per_waba`.

Keep provider values and units as supplied. Numeric-looking field names can carry tier strings in the published schema. A rolling messaging limit and a messages-per-second throughput limit are different scheduling constraints.

### 7.5 Phone name and quality/throughput

| Field | Discriminator/data | Recommended handling |
| --- | --- | --- |
| [`phone_number_name_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/phone_number_name_update) | `decision`: `APPROVED`, `DEFERRED`, `PENDING`, `REJECTED`; display name and reason | Refresh sender display-name state |
| [`phone_number_quality_update`](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/phone_number_quality_update) | `event`, display number, limit/throughput information | Refresh sender capability projection |

The quality/throughput reference documents events including `ONBOARDING` and `THROUGHPUT_UPGRADE`. It still includes legacy `old_limit`/`current_limit` fields with a February 2026 removal notice. That date has passed at this research date; do not build a new required-field dependency on those properties just because an old example contains them. Verify current payloads and prefer the current capability schema.

### 7.6 `security`

The [security reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/security) defines:

- `PIN_CHANGED`: business phone PIN changed/enabled.
- `PIN_RESET_REQUEST`: request to turn off two-step verification.
- `PIN_REQUEST_SUCCESS`: reset flow completed to turn off two-step verification.

Retain sender identity, requester information when present, and event time. Alert appropriate operators. These are notifications of security changes, not instructions to reset a PIN automatically.

## 8. Marketing preferences, commerce, and partner events

### 8.1 `user_preferences`

The [preference reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/user_preferences) provides `value.user_preferences[]`, including:

- `wa_id`: user identifier.
- `category="marketing_messages"`.
- `value="stop"` or `value="resume"`.
- Timestamp and explanatory detail.

These events reflect Meta's marketing preference control. They are not the same as a customer typing STOP in a chat. The reference explicitly says Interested/Not interested feedback does not trigger this webhook.

Recommended handling: retain the provider preference and its event time, enforce the applicable marketing restriction, and keep local consent rules separately. A provider `resume` should not automatically erase an unrelated manual opt-out or establish consent for every message category. Resolve delayed/replayed preference events deterministically.

### 8.2 `automatic_events`

The [automatic-event reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/automatic_events) covers eligible, opted-in Click-to-WhatsApp conversion detection. `value.automatic_events[]` can contain event names `LeadSubmitted` and `Purchase`, plus timestamp, ad attribution, and relevant custom data.

Use these for conversion analytics if enabled. They are not replacements for a trusted order/payment system and do not mean every chat generates conversion events.

### 8.3 `payment_configuration_update`

The [payment-configuration reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/payment_configuration_update) covers gateway setup/lifecycle for supported regional Payments APIs. The documented `status` values include `Active`, `Needs Connecting`, and `Needs Testing`.

Keep configuration/provider identifiers and update times. This field reports configuration readiness, not confirmation that a specific customer payment settled.

### 8.4 `partner_solutions`

The [partner-solution reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/partner_solutions) uses `SOLUTION_CREATED` / `SOLUTION_UPDATED`, a solution ID, and `solution_status`. Status values include `DRAFT`, `INITIATED`, `ACTIVE`, `REJECTED`, `PENDING_DEACTIVATION`, and `DEACTIVATED`.

Use this only if OpenPing participates in the relevant multi-partner workflow. These statuses belong to partner integrations, not messages or campaigns.

## 9. Business-app coexistence and synchronization

Coexistence connects eligible WhatsApp Business app usage with Cloud API integrations. The following fields have distinct directions and schemas.

### 9.1 `smb_message_echoes`

The [echo reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/smb_message_echoes) uses `value.message_echoes[]` to describe sends, edits, and revocations performed through the Business app or linked devices.

An echo describes an **outgoing business message**, even though OpenPing receives it as an HTTP callback. Do not insert it as a new incoming customer message or resend it. Reconcile by provider message ID and direction; retain the source channel. The reference includes edit/revoke echo shapes, whose availability should be checked separately from ordinary incoming edit support.

### 9.2 `smb_app_state_sync`

The [state-sync reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/smb_app_state_sync) uses `value.state_sync[]` with `type="contact"`, contact details, action, and metadata timestamp.

- `action="add"` can represent adding **or editing** a contact.
- `action="remove"` represents removal from the synchronized address book.

Maintain synchronized contact state without deleting the application's message history or unrelated contact data. Scope by the originating business sender and define replay/order rules.

### 9.3 `history`

The [history reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/history) describes history import using phases, chunks, progress, threads, and messages. Notifications can include thousands of messages; capture first and process asynchronously.

Important distinctions:

- Imported historical messages are not new real-time customer requests. Suppress welcome messages, keyword automation, and other unintended side effects during import.
- Chunks may arrive out of order. Use the documented phase/chunk/progress metadata and idempotent message upserts.
- Media placeholders can be supplemented by later history events; do not assume the first message representation is complete.
- History message statuses have their own vocabulary, including uppercase `PENDING`, `SENT`, `DELIVERED`, `READ`, `PLAYED`, and `ERROR`. Do not blindly reuse the live lowercase status parser.
- A declined history-sharing request can produce an error response; distinguish lack of consent from an infrastructure failure.

This feature-specific synchronization does not provide a general API for replaying arbitrary historical webhook notifications.

## 10. Feature-specific events beyond the overview

### 10.1 Calling

The [Calling API/Webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/reference) documents `field="calls"`:

| Collection/discriminator | Examples | Meaning |
| --- | --- | --- |
| `value.calls[].event` | `connect`, `terminate` | Call signaling/termination events |
| `value.calls[].event` | `call_created` | SIP call attempt event described in the dedicated section |
| `value.statuses[].status` | `RINGING`, `ACCEPTED`, `REJECTED` | Call progress statuses |

Calling statuses must not be passed into a message DLR reducer simply because they also appear in a collection called `statuses`. Call IDs (`wacid...`) and message IDs (`wamid...`) identify different resources.

User calling-permission replies can arrive as interactive messages with `call_permission_reply`, `response="accept"` or `"reject"`, expiry, and source. Store calling permission separately from marketing preference and local consent.

Calling introduces latency-sensitive signaling and separate eligibility/configuration requirements. The retrieved reference contains a broad SIP-related webhook caveat and a dedicated `call_created` SIP section; confirm the applicable configuration/version before promising exact SIP event behavior.

### 10.2 Groups

The [Groups webhook guide](https://developers.facebook.com/documentation/business-messaging/whatsapp/groups/webhooks) documents:

| Subscription field | Example `value.groups[].type` values | Meaning |
| --- | --- | --- |
| `group_lifecycle_update` | `group_create`, `group_delete` | Group lifecycle results |
| `group_participants_update` | `group_participants_add`, `group_participants_remove`, `group_join_request_created`, `group_join_request_revoked` | Membership and join requests |
| `group_settings_update` | `group_settings_update` | Settings-change results |
| `group_status_update` | `group_suspend`, `group_suspend_cleared` | Group suspension state |

Keep group ID, operation/request ID, participant results, and errors. A bulk operation may partially fail. A group callback is not proof that every participant operation succeeded.

Group delivery/read callbacks still use the `messages` family, with group and participant details. Deduplicate at the appropriate message/group/participant/status scope rather than collapsing every participant's result into one observation.

### 10.3 Standby

Meta's dedicated [Standby reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/standby) documents `field="standby"` with nested `value.standby.messages[]`, `message_echoes[]`, or `statuses[]`.

That wrapper is different from ordinary `value.messages[]`. Retain the delivery context and apply the relevant handover/ownership rules before responding or running automation. The retrieved page has incomplete prerequisite/behavior sections, so this research does not infer universal availability or entitlement to act on standby messages.

### 10.4 Fields identified in override documentation

The [callback override reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override#supported-webhook-fields) additionally names:

- `message_echoes`
- `consumer_profile`
- `messaging_handovers`
- `account_settings_update`

These are field names supported by that routing feature, not evidence that OpenPing supports their payloads. The linked general message-echo page did not yield a usable reference during research. Do not invent a schema for those fields or copy Facebook Messenger payload shapes into WhatsApp handlers merely because names overlap.

Retain such events if encountered and consult the current feature-specific reference/account configuration before implementing business actions. Keep `message_echoes`, `smb_message_echoes`, and nested standby echoes distinct until their schemas/source semantics have been validated.

### 10.5 Pricing and other resource-specific notifications

The retrieved documentation index also contains a `pricing` reference entry, but that URL returned generic site content rather than a usable event specification. This guide therefore does not assert that `pricing` is a subscribable field on that evidence alone.

Pricing information inside message status callbacks and account pricing-tier changes are verified separately above. Specialized payments, Flows, marketing, and other product APIs can have their own event contracts; do not treat this WABA inventory as a universal catalog for every Meta product.

## 11. Representative payload examples

All examples below use synthetic identifiers. They illustrate structure; they are not signed live captures or fixtures to post against production records.

### 11.1 Full incoming-message envelope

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
              "phone_number_id": "PHONE_EXAMPLE",
              "display_phone_number": "BUSINESS_NUMBER_EXAMPLE"
            },
            "messages": [
              {
                "from": "CUSTOMER_EXAMPLE",
                "id": "wamid.INCOMING_EXAMPLE",
                "timestamp": "1792368000",
                "type": "text",
                "text": {"body": "Where is my order?"}
              }
            ]
          }
        }
      ]
    }
  ]
}
```

### 11.2 Delivery failure: a `value` fragment

Put this inside the same envelope's `field="messages"` change:

```json
{
  "messaging_product": "whatsapp",
  "metadata": {"phone_number_id": "PHONE_EXAMPLE"},
  "statuses": [
    {
      "id": "wamid.OUTGOING_EXAMPLE",
      "status": "failed",
      "timestamp": "1792368010",
      "recipient_id": "CUSTOMER_EXAMPLE",
      "errors": [
        {
          "code": 131049,
          "title": "Illustrative provider delivery rejection",
          "error_data": {"details": "Retain the actual provider details here"}
        }
      ]
    }
  ]
}
```

The code is an example from the [status reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages/status); the explanatory strings here are synthetic, not a quoted provider response.

### 11.3 Template lifecycle: a complete `change` fragment

```json
{
  "field": "message_template_status_update",
  "value": {
    "event": "PAUSED",
    "message_template_id": 123456789,
    "message_template_name": "order_update",
    "message_template_language": "en_US",
    "reason": "NONE",
    "other_info": {"title": "FIRST_PAUSE"}
  }
}
```

### 11.4 Upcoming category change: a `change` fragment

```json
{
  "field": "template_category_update",
  "value": {
    "message_template_id": 123456789,
    "message_template_name": "order_update",
    "message_template_language": "en_US",
    "new_category": "UTILITY",
    "correct_category": "MARKETING",
    "category_update_timestamp": 1792454400
  }
}
```

Here, the effective current category is `UTILITY`. `MARKETING` is the scheduled future category. See section 6.4 before mapping the property names into local columns.

### 11.5 Provider marketing preference: a `change` fragment

```json
{
  "field": "user_preferences",
  "value": {
    "messaging_product": "whatsapp",
    "metadata": {"phone_number_id": "PHONE_EXAMPLE"},
    "user_preferences": [
      {
        "wa_id": "CUSTOMER_EXAMPLE",
        "category": "marketing_messages",
        "value": "stop",
        "timestamp": 1792368020
      }
    ]
  }
}
```

### 11.6 Reaction removal: a `messages[]` item

```json
{
  "from": "CUSTOMER_EXAMPLE",
  "id": "wamid.REACTION_EVENT_EXAMPLE",
  "timestamp": "1792368030",
  "type": "reaction",
  "reaction": {"message_id": "wamid.ORIGINAL_MESSAGE_EXAMPLE"}
}
```

### 11.7 Flow completion: a `messages[]` item

```json
{
  "from": "CUSTOMER_EXAMPLE",
  "id": "wamid.FLOW_REPLY_EXAMPLE",
  "timestamp": "1792368040",
  "type": "interactive",
  "interactive": {
    "type": "nfm_reply",
    "nfm_reply": {
      "name": "flow",
      "body": "Sent",
      "response_json": "{\"flow_token\":\"FORM_EXAMPLE\",\"order_reference\":\"ORDER_EXAMPLE\"}"
    }
  }
}
```

Decode `response_json` separately, validate the expected form/version, and scope correlation to the right customer/business context. A valid webhook signature does not make arbitrary form fields safe to use without application validation.

## 12. Recommended classification and storage

### 12.1 Dispatch order

```text
Authenticate the original callback body.
Persist the callback durably.
For every entry and change:
    Choose the field-specific parser.
    Resolve authorized app/account/sender scope for that field.
    For messages:
        Process every incoming message by type and interactive subtype.
        Process every outgoing status by status value and attempt identity.
        Process top-level errors separately.
    For templates:
        Parse lifecycle, quality, components, or category semantics.
    For account/phone/preferences/sync/calls/groups:
        Use the dedicated discriminator and resource identifiers.
    Retain unrecognized event content for review/reprocessing.
Apply idempotent state changes and durable downstream side effects.
```

This is a proposed architecture, not OpenPing's current control flow. A callback can contain several independent changes. One unsupported element should not silently discard the remaining batch.

### 12.2 Useful normalized event fields

| Information | Purpose |
| --- | --- |
| Internal event ID and raw callback reference | Auditable processing and replay |
| Receiving app/endpoint context | Trusted signing/routing context |
| Subscription field and original subtype/status/event | Preserve the exact provider semantics |
| WABA, phone, portfolio, group, or solution ID as applicable | Correct resource and tenant scope |
| Message/attempt/target IDs | Correlate a message, its status, or its mutation |
| Provider event time, received time, processed time | Ordering policy and latency measurement |
| Original payload and parser version | Reprocess unknown/new versions |
| Processing outcome and retry/quarantine information | Operational recovery |

Use an internal normalized name such as `message.received`, `message.delivery_status`, or `template.category_scheduled` if useful, but retain the provider field and discriminator. Such names would be our application vocabulary, not Meta subscription fields.

### 12.3 Idempotency depends on the family

| Family | Identity/order considerations |
| --- | --- |
| Incoming message | Account/sender plus incoming `wamid` |
| Message status | Account, provider ID, status, event time; include participant context for groups |
| Edit/revoke | Mutation event ID and original-message ID |
| Reaction | Reaction event ID plus original message/customer identity; removal is a valid change |
| Template/account/security | Resource, field, event/time or provider event ID when available; reconcile authoritative current state |
| Preference | Customer/business/category, value, and time; preserve ordering/source precedence |
| History | Import context, phase/chunk, thread/message IDs; safely merge later enrichment |
| Calling | Call ID and call event/status; distinct from message IDs |

An identical-body hash can detect exact transport duplicates, but not every logical duplicate in a different batch. Deduplicating by outgoing `wamid` alone would discard legitimate later statuses.

Retain unknown values and allow deliberate schema evolution. Do not manufacture a guessed status or automatically trigger outbound sends from unrecognized events.

## 13. OpenPing implementation coverage and gaps

Reviewed files: [`webhooks/controller.py`](../../api/modules/webhooks/controller.py), [`webhooks/route.py`](../../api/modules/webhooks/route.py), [`broadcasts/delivery.py`](../../api/modules/broadcasts/delivery.py), and [`broadcasts/model.py`](../../api/modules/broadcasts/model.py).

“Handled” means a code path exists. It does not imply full event-history storage, production subscription enablement, or comprehensive test coverage.

| Event family | Current implementation |
| --- | --- |
| Incoming ordinary messages | Only extracts STOP/START-style keywords from text, template button text, or interactive button titles; no complete conversation/message inbox |
| `sent`, `delivered`, `read`, `failed` | Mapped to local uppercase statuses and reconciled through durable receipt rows |
| `played` and unknown status values | Ignored by the status mapping |
| Outgoing failure details | Uses the first error from a failed status; does not retain the full errors array/history |
| Top-level `value.errors[]` / incoming `messages[].errors[]` | No dedicated error handler found |
| Template lifecycle | Maps a subset; `REINSTATED` becomes `APPROVED`; unknown/non-mapped events are logged without a status transition |
| Template quality | Applies `new_quality_score` to a known local template |
| Template components | Refetches current components with a limit of five fetches per callback and five-second timeout per fetch |
| Completed template category change | Applies `new_category` to a known local template |
| Scheduled template category change | Does not store `correct_category` or scheduled effective time |
| Provider `user_preferences` | No handler; this is separate from the existing STOP/START keyword behavior |
| Account, capability, phone-name/quality, security | No dedicated handlers |
| Coexistence echoes, contact sync, history | No dedicated handlers |
| Automatic conversions, payment configuration, partner solutions | No dedicated handlers |
| Calls, groups, standby, other feature-specific fields | No dedicated handlers |
| Unknown fields/unsupported content | Generally acknowledged without a durable raw inbox for later replay |

### 13.1 Template mapping details

The local `_EVENT_STATUSES` set includes `APPROVED`, `REJECTED`, `PAUSED`, `DISABLED`, `PENDING`, `PENDING_DELETION`, `DELETED`, `IN_APPEAL`, and `LIMIT_EXCEEDED`. `REINSTATED` is aliased to `APPROVED`.

There is no explicit local transition for `ARCHIVED`, `UNARCHIVED`, or `LOCKED`. `FLAGGED` intentionally does not set a new status. Review whether warnings/locks/archival require separate fields or a resource refresh, rather than expanding a single status column indiscriminately.

For category notifications, the current handler reads `new_category` only. In the upcoming-change form this is the current category, so it does not directly apply `correct_category` early; it also loses the planned change/time. A dedicated scheduled-category projection is needed if operators must see that warning.

### 13.2 Delivery and preference ordering

The current receipt priority is `SENT < FAILED < DELIVERED < READ`, protecting strong delivery evidence from late lower-level callbacks. It is a local projection rule, not a universal provider ordering.

Existing receipts retain unmatched early callbacks until the sender stores its `wamid`. They preserve a latest state, not the complete provider event stream or timestamps.

STOP and START use repeatable database upsert/delete operations. That does not solve event ordering: an older STOP redelivered after a newer START can change the final preference incorrectly. Provider preferences and imported history would need their own source-aware ordering rules before integration.

### 13.3 Evidence and runtime limits

The repository contains signed callback and ordering/concurrency fixtures in [`test_broadcasts_api.py`](../../api/test_broadcasts_api.py) and [`test_broadcast_edge_cases.py`](../../api/test_broadcast_edge_cases.py). The [earlier validation record](../broadcast/testing-2026-10-18.md) documents previous test/live evidence.

This research is a static code/documentation review. It does not confirm dashboard subscriptions, current production field eligibility, or real receipt of every event in the catalog. No application code, Meta configuration, or live message sends were changed.

## 14. Test and implementation checklist

### 14.1 Highest-priority work for current OpenPing

- [ ] Retain authenticated raw callbacks and normalized events with an explicit retention policy.
- [ ] Define inbound message/conversation records and account/phone/contact association.
- [ ] Handle every supported incoming type without assuming text or a contacts array.
- [ ] Preserve all three message-error locations and every errors-array element.
- [ ] Define unknown/playback status handling without corrupting message delivery state.
- [ ] Add provider marketing preferences while preserving local consent-source precedence.
- [ ] Track scheduled versus effective template category changes.
- [ ] Handle/reconcile archival, unarchival, edit-lock, and quality-warning template events.
- [ ] Process relevant account restrictions, permission revocations, sender capability, and security changes.
- [ ] Keep slow work outside callback acknowledgment and make side effects idempotent.

### 14.2 Event-specific tests

| Fixture/scenario | Expected property |
| --- | --- |
| Text, media, contact cards, location, and order | Correct type-specific parsing; missing text is valid |
| Template quick reply versus interactive button/list | Correct subtype and stable response identifiers |
| Flow response with invalid embedded JSON | Predictable validation/quarantine without losing the batch |
| System number change without contacts | No crash; explicit identity handling |
| Reaction add then removal without emoji | Reaction state reflects both events |
| Edit reported as unsupported | Retained with the documented availability limitation |
| Revoke/edit before original message | Mutation retained for later reconciliation |
| All core DLR statuses plus played/unknown | Correct state projection and explicit unsupported-value policy |
| READ without DELIVERED; late SENT/FAILED | No regression; inclusive delivery accounting remains correct |
| Callback before send-result commit | Receipt retained and reconciled |
| Several entries/changes/statuses/errors | Every applicable element processed |
| Upcoming then completed category update | Future category is not applied prematurely |
| Archived/unarchived/locked template | Correct availability/editing policy or authoritative refetch |
| Provider stop/resume plus local manual opt-out | Marketing restrictions respect source precedence |
| Preference events replayed out of order | Deterministic latest valid state |
| Partner event with portfolio entry ID | WABA extracted according to field schema |
| History replay/out-of-order/enrichment | Import deduplication; no accidental new-message automation |
| Business-app outgoing echo | Classified as outgoing; no duplicate send |
| Call statuses in `field="calls"` | Never passed to the message DLR reducer |
| Group status per participant | Participant outcomes are not collapsed incorrectly |
| Standby nested payload | Correct wrapper parser and ownership policy |
| Unknown field/value | Preserved for review; no invented behavior |

Feature-specific work should follow an explicit product decision. The event catalog identifies the surface area; it does not require implementing calling, groups, payments, or coexistence immediately.

## 15. Sources, ambiguities, and verification limits

### 15.1 Official documentation consulted

Research used the [official documentation index](https://developers.facebook.com/documentation/business-messaging/whatsapp/llms.txt), [webhook overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview), and dedicated references linked at the corresponding tables/sections.

The retrieved message-reference categories were: audio, button, contacts, document, edit, errors, group, image, interactive, location, order, reaction, revoke, status, sticker, system, text, unsupported, and video, plus the messages overview. These reference categories include errors/statuses/group contexts; they are not all `messages[].type` values.

The dedicated references for all 19 overview fields were retrieved. Additional official sources reviewed were [Groups webhooks](https://developers.facebook.com/documentation/business-messaging/whatsapp/groups/webhooks), [Calling reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/reference), [calling permissions](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/user-call-permissions), [Standby](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/standby), and [callback overrides](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/override).

### 15.2 Important documentation qualifications

- The overview contains 19 fields, while other official feature pages name additional fields. Do not treat one table as the complete immutable subscription schema.
- The edit reference currently warns that ordinary edit callbacks are temporarily unsupported and are delivered as unsupported messages instead.
- The retrieved phone-quality page still includes legacy removal notices whose dates have passed. Schema examples can lag product behavior.
- Some official syntax examples contain comments, placeholders, or incomplete JSON. The illustrative JSON in this guide is independently formatted and validated.
- The Calling reference has configuration-dependent SIP guidance that needs confirmation for a specific deployment.
- The Standby reference has incomplete explanatory sections. Its published payload structures are useful, but missing prerequisites cannot be inferred safely.
- The message-echo and pricing index URLs did not provide usable dedicated specifications during retrieval. This guide records that limitation rather than deriving schemas from the URL names.

### 15.3 What this work verifies

This guide verifies the documented event distinctions against retrieved official references and maps them to the current repository. It does not prove feature entitlement, complete provider delivery, production deployment readiness, or handling at 7 million recipients.

Application recommendations are explicitly described as recommendations. Unknown or changing provider fields should be retained and reviewed against the current API version rather than silently discarded or treated as already implemented.

Document checks validated local links/section anchors, all seven JSON examples, and the embedded Flow response JSON. The 19-field inventory and template/account lifecycle event values were checked against the retrieved official references. OpenPing's documented mappings were checked against its source constants without importing the application or accessing a database. Runtime integration suites were not rerun for this documentation-only task.
