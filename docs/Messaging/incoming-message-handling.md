# Incoming messages and contact association

Research date: **19 October 2026**. Group 2 study guide. Inbox storage and routing below are proposed, not implemented.

The decided design and build plan is in [inbox.md](inbox.md).

## What an incoming event represents

An inbound message belongs to a receiving business number and a customer identity. It is not inherently a broadcast recipient: a person can reply outside a campaign or appear in multiple contact lists. Treat campaign attribution as a separate, optional relationship.

Study Meta's [messages webhook reference](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/reference/messages) alongside the existing [event catalog](whatsapp-webhook-event-types.md). The developer page returned HTTP 429 during this research, so verify its current payload contract before implementing a general inbox. The receiving `metadata.phone_number_id`, WABA entry ID, message ID, sender identity, type, timestamp, and reply context are the important routing inputs to investigate.

## Current OpenPing behavior

The [inbound handler](../../api/modules/webhooks/controller.py) recognizes STOP/START-style replies and updates [opt-outs](../../api/modules/broadcasts/model.py) by WABA and normalized phone. It does not create a general inbox-message record or conversation history. The [contact model](../../api/modules/contacts/model.py) is owner-scoped; matching a phone globally would cross account boundaries. The [connection model](../../api/modules/whatsapp/model.py) currently represents one deployment-wide connection.

Duplicate STOP events are harmless because insertion uses the opt-out uniqueness constraint. However, a delayed START can still change a newer STOP: duplicate safety and chronological conflict handling are different problems.

## Proposed processing model

1. Authenticate the callback and validate its structure before interpreting message content.
2. Resolve a registered receiving number and its account. Never derive ownership solely from a user-controlled sender phone or display name.
3. Persist a durable inbound identity, receive time, provider timestamp, type, and minimally necessary content. Deduplicate by account/receiving number and provider message ID.
4. Associate an existing contact only within the resolved owner/account scope. Preserve unmatched messages for an explicit inbox or review policy rather than silently assigning them to an arbitrary contact.
5. Apply consent actions under a defined ordering policy, and process other message types through explicit handlers. Unknown types should remain inspectable without breaking the whole callback.

An optional reply-context provider ID can help attribute a reply to an outgoing message. Matching only by phone cannot reliably identify a campaign when several campaigns have contacted the same person.

## Pending decisions

Decide whether contacts can be created automatically, how shared business numbers map to local owners, what text/media metadata is retained, who may access inbox content, and how replies affect consent. Define how invalid timestamps and reordered STOP/START events are handled. Do not treat removal of an opt-out row as complete evidence that all consent requirements have been satisfied.

Meta's [Business Messaging Policy](https://business.whatsapp.com/policy) requires recipient permission and honoring opt-out requests. The proposed storage model should retain enough evidence to explain consent changes without unnecessarily retaining entire callback bodies.

## Future verification plan

Plan cases for duplicate messages, unmatched contacts, the same phone in two owners' lists, different receiving numbers, reply-context attribution, unsupported message types, and reordered consent actions. No inbox implementation or tests are performed here.
