"""Fan one broadcast out to its recipients.

Meta has no bulk send, so this is the loop that makes a broadcast a broadcast:
one Graph call per recipient, bounded concurrency, and a per-recipient result
written back so a partial send is legible afterwards.

ponytail: runs as a FastAPI background task in this process. A restart
mid-broadcast leaves recipients PENDING — they are still on the row, so
nothing is lost, but nothing resumes them either. Move this to a worker queue
when a broadcast has to survive a deploy.
"""

import asyncio
import logging

import httpx
from sqlalchemy import update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.broadcasts.model import Broadcast, BroadcastRecipient
from modules.broadcasts.payload import MissingValue, build_components
from modules.contacts.model import Contact
from modules.db.session import engine
from modules.environment_variable_settings import settings
from modules.templates.model import Template, utcnow
from modules.whatsapp import client as whatsapp

logger = logging.getLogger(__name__)

# Recipients claimed and committed per pass.
_CHUNK = 200
# A single send is one small POST; the 30s default is for template CRUD.
_SEND_TIMEOUT = httpx.Timeout(15.0)

# Errors that say "not now" rather than "not ever". These must not become
# FAILED: a rate-limited recipient is perfectly deliverable in a minute, and
# burying it in a terminal state loses it, because Resume only picks up
# PENDING. Anything not listed here is treated as a real rejection.
_TRANSIENT_HTTP = {408, 429, 500, 502, 503, 504}
_TRANSIENT_CODES = {
    4,       # application request limit reached
    80007,   # rate limit issues
    130429,  # Cloud API throughput limit
    131056,  # pair rate limit (too many messages to one recipient)
    133016,  # temporary account restriction
}


def _is_transient(error: "whatsapp.MetaApiError") -> bool:
    """Worth trying again, as opposed to permanently refused.

    A missing `code` means the Graph API was never reached at all — a timeout
    or a DNS failure — which is the clearest retryable case of the lot.
    """
    if error.code is None:
        return True
    return error.code in _TRANSIENT_CODES or error.status_code in _TRANSIENT_HTTP


async def _send_one(
    recipient: BroadcastRecipient,
    *,
    template: Template,
    variables: dict,
    contact: Contact | None,
    marketing: bool,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> bool:
    """Send to one recipient and record the outcome on the row.

    Returns True if the failure was transient, which tells the caller to stop
    the fan-out rather than keep hammering a rate limit.

    Never raises: one refused recipient — a frequency cap, a number that is
    not on WhatsApp — must not take down the other nine thousand.
    """
    try:
        components = build_components(template.components, variables, contact)
    except MissingValue as error:
        # Caught before the call: Meta would refuse it anyway, and this way
        # the row says which variable was empty instead of quoting a Graph
        # error about parameter counts.
        recipient.status = "FAILED"
        recipient.error = str(error)
        recipient.updated_at = utcnow()
        return False
    except Exception:
        # A stored component this cannot read. Nothing has been sent, so
        # FAILED is the honest state — and letting it escape would discard
        # the whole chunk's results, including recipients Meta already
        # accepted, and leave them PENDING for Resume to send again.
        logger.exception(
            "Could not build the payload for recipient %s", recipient.id
        )
        recipient.status = "FAILED"
        recipient.error = "This template could not be filled in for this contact"
        recipient.updated_at = utcnow()
        return False

    async with semaphore:
        try:
            response = await whatsapp.send_template_message(
                to=recipient.phone,
                name=template.name,
                language=template.language,
                components=components,
                marketing=marketing,
                client=client,
                timeout=_SEND_TIMEOUT,
            )
        except whatsapp.MetaApiError as error:
            transient = _is_transient(error)
            # Back to PENDING, not FAILED: nothing was sent, and Resume only
            # looks at PENDING. Marking a rate limit terminal would quietly
            # drop every recipient caught in the burst.
            recipient.status = "PENDING" if transient else "FAILED"
            recipient.error_code = error.code
            recipient.error = error.message
            recipient.updated_at = utcnow()
            return transient

    # Read defensively: Meta accepted the message, so this must not raise —
    # an exception here would discard a send that has already been billed for.
    # A missing id costs us delivery tracking, not the message.
    messages = response.get("messages") if isinstance(response, dict) else None
    message_id = None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        message_id = messages[0].get("id")

    # SENT here means Meta accepted it, not that it reached a handset. Only the
    # delivery webhook moves a row past this, keyed by the wamid above.
    recipient.message_id = str(message_id) if message_id else None
    recipient.status = "SENT"
    recipient.error = None
    recipient.error_code = None
    recipient.updated_at = utcnow()
    return False


async def run_broadcast(broadcast_id: int) -> None:
    """Send every PENDING recipient of a broadcast.

    Idempotent by recipient status, so a re-run after a crash picks up where
    it stopped rather than double-charging for everyone already sent.
    """
    # expire_on_commit=False because this function commits once per chunk and
    # keeps using the same Broadcast and Template rows afterwards. With the
    # default, every commit expires them and the next attribute read is a lazy
    # load — which raises MissingGreenlet on asyncpg rather than reloading.
    async with AsyncSession(engine, expire_on_commit=False) as session:
        broadcast = await session.get(Broadcast, broadcast_id)
        if broadcast is None:
            logger.warning("Broadcast %s vanished before sending", broadcast_id)
            return

        # Claim the broadcast before doing anything else, as one conditional
        # UPDATE. The controller's "already sending" check cannot be the gate:
        # background tasks only start after the response is flushed, so two
        # retries pressed at once both read QUEUED, both pass it, and both fan
        # out over the same PENDING rows — every recipient messaged, and
        # charged for, twice. Losing this race is normal, not an error.
        claimed = await session.execute(
            update(Broadcast)
            .where(Broadcast.id == broadcast_id, Broadcast.status != "SENDING")
            .values(status="SENDING", updated_at=utcnow())
        )
        await session.commit()
        if not claimed.rowcount:
            logger.info(
                "Broadcast %s is already sending; not starting a second fan-out",
                broadcast_id,
            )
            return
        # The row was updated through Core, so the ORM copy is stale.
        broadcast.status = "SENDING"

        template = await session.get(Template, broadcast.template_id)
        if template is None:
            broadcast.status = "FAILED"
            broadcast.error = "The template was deleted before the broadcast started"
            broadcast.updated_at = utcnow()
            session.add(broadcast)
            await session.commit()
            return

        marketing = broadcast.category == "MARKETING"
        variables = broadcast.variables or {}
        semaphore = asyncio.Semaphore(max(1, settings.broadcast_concurrency))

        rate_limited = False

        try:
            async with httpx.AsyncClient(timeout=_SEND_TIMEOUT) as client:
                while True:
                    # Claim the chunk before sending it, as one committed
                    # UPDATE. This is what closes the crash window: a process
                    # that dies mid-chunk leaves these rows IN_FLIGHT, not
                    # PENDING, so Resume cannot re-send someone Meta may
                    # already have accepted and billed for. SKIP LOCKED means
                    # two workers can share one broadcast without overlapping.
                    claimable = (
                        select(BroadcastRecipient.id)
                        .where(
                            BroadcastRecipient.broadcast_id == broadcast_id,
                            BroadcastRecipient.status == "PENDING",
                        )
                        .order_by(BroadcastRecipient.id)
                        .limit(_CHUNK)
                        .with_for_update(skip_locked=True)
                    )
                    claimed = await session.execute(
                        update(BroadcastRecipient)
                        .where(BroadcastRecipient.id.in_(claimable))
                        .values(status="IN_FLIGHT", updated_at=utcnow())
                        .returning(BroadcastRecipient.id)
                    )
                    claimed_ids = [row[0] for row in claimed]
                    await session.commit()
                    if not claimed_ids:
                        break

                    pending = (
                        await session.exec(
                            select(BroadcastRecipient)
                            .where(BroadcastRecipient.id.in_(claimed_ids))
                            .order_by(BroadcastRecipient.id)
                        )
                    ).all()

                    # One query for the chunk's contacts rather than one per
                    # recipient: the mapping usually reads contact.name, and
                    # N+1 here would be N+1 round trips per broadcast.
                    contact_ids = [r.contact_id for r in pending if r.contact_id]
                    contacts = {}
                    if contact_ids:
                        contacts = {
                            contact.id: contact
                            for contact in (
                                await session.exec(
                                    select(Contact).where(Contact.id.in_(contact_ids))
                                )
                            ).all()
                        }

                    # return_exceptions=True so one unexpected error cannot
                    # cancel the chunk: without it, gather propagates at once,
                    # the results of every sibling send are thrown away, and
                    # recipients Meta already accepted stay PENDING for Resume
                    # to send a second time.
                    outcomes = await asyncio.gather(
                        *(
                            _send_one(
                                recipient,
                                template=template,
                                variables=variables,
                                contact=contacts.get(recipient.contact_id),
                                marketing=marketing,
                                client=client,
                                semaphore=semaphore,
                            )
                            for recipient in pending
                        ),
                        return_exceptions=True,
                    )

                    for recipient, outcome in zip(pending, outcomes):
                        if outcome is True:
                            rate_limited = True
                            continue
                        if not isinstance(outcome, BaseException):
                            continue
                        # _send_one is written not to raise, so this is a bug
                        # rather than a rejection — and the recipient's real
                        # state is unknown. FAILED rather than PENDING on
                        # purpose: Resume must not risk billing for a message
                        # Meta may already have accepted.
                        logger.error(
                            "Unexpected error sending to recipient %s: %r",
                            recipient.id,
                            outcome,
                        )
                        recipient.status = "FAILED"
                        recipient.error = (
                            "The send failed unexpectedly; check before resending"
                        )
                        recipient.updated_at = utcnow()

                    session.add_all(pending)
                    await session.commit()

                    if rate_limited:
                        # Every transient failure went back to PENDING, so
                        # carrying on would re-claim the same rows and spin
                        # against the limit. Stop and let Resume be the
                        # deliberate retry, once the window has moved.
                        logger.warning(
                            "Broadcast %s stopped early: Meta rate-limited the send",
                            broadcast_id,
                        )
                        break
        except Exception:
            logger.exception("Broadcast %s failed mid-send", broadcast_id)
            broadcast.status = "FAILED"
            broadcast.error = "The send stopped part way through. Recipients still marked pending were not messaged."
        else:
            if rate_limited:
                # The fan-out itself stopped short, which is what FAILED means
                # here. The recipients are PENDING and Resume picks them up.
                broadcast.status = "FAILED"
                broadcast.error = (
                    "Meta rate-limited the send, so it stopped early. The "
                    "recipients still pending were not messaged — press "
                    "Resume to continue."
                )
            else:
                broadcast.status = "COMPLETED"

        broadcast.completed_at = utcnow()
        broadcast.updated_at = utcnow()
        session.add(broadcast)
        await session.commit()
