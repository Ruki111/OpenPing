import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import Depends, HTTPException, UploadFile, status
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.repositories import reports
from app.models.broadcasts import Broadcast
from app.temporal.broadcasts import signal_broadcast, start_broadcast
from app.repositories.broadcasts import BroadcastRepository
from app.schemas.broadcasts import BroadcastCreate, BroadcastPreview, BroadcastTest
from app.models.contacts import Contact, phone_digits
from app.repositories.contacts import ContactRepository
from app.services.contacts import ContactService
from app.core.db import get_session
from app.core.settings import settings
from app.utils import allowance
from app.utils.contact_parser import normalize_phone
from app.utils.message_errors import ERROR_LABELS
from app.utils.message_payload import (
    MissingValue,
    MEDIA_SCHEDULE_DAYS,
    build_components,
    media_outlives_upload,
    missing_variables,
    required_variables,
    unsupported_reason,
)
from app.services.messages import MessageService, SenderBusy, get_message_service
from app.models.templates import Template, utcnow
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateService, with_sample_media
from app.core import audience
from app.models.uploads import Upload
from app.repositories.uploads import UploadRepository
from app.services.uploads import UploadService
from app.core import whatsapp_client as whatsapp
from app.core.whatsapp_connection import configuration_error

logger = logging.getLogger(__name__)

# Meta will not send an unapproved template, and a broadcast is the wrong
# place to find that out.
_SENDABLE_STATUS = "APPROVED"

_PAUSABLE = ("QUEUED", "SENDING", "WAITING")
_CANCELLABLE = ("QUEUED", "SENDING", "WAITING", "PAUSED")

_MEDIA_TYPES = {
    "image/jpeg": ("image", 5 * 1024 * 1024),
    "image/png": ("image", 5 * 1024 * 1024),
    "video/mp4": ("video", 16 * 1024 * 1024),
    "video/3gpp": ("video", 16 * 1024 * 1024),
    "application/pdf": ("document", 100 * 1024 * 1024),
}


def error_label(recipient: dict) -> str | None:
    """`recipient` is a recipient row dict (see BroadcastService.recipients)."""
    return ERROR_LABELS.get(recipient["error_code"]) or recipient["error"]


def _require_sending_configured() -> None:
    if error := configuration_error():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"WhatsApp configuration is invalid: {error}",
        )
    if not settings.meta_sending_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Sending is not configured. Finish onboarding to connect "
                "your WhatsApp number."
            ),
        )


def delivery_outcome(counts: dict[str, int]) -> str:
    """Separate message delivery from the worker's COMPLETED run state."""
    if counts.get("PENDING"):
        return "PENDING"
    if counts.get("IN_FLIGHT"):
        return "UNKNOWN"
    accepted = sum(counts.get(key, 0) for key in ("SENT", "DELIVERED", "READ"))
    if counts.get("FAILED"):
        return "PARTIAL_FAILURE" if accepted else "FAILED"
    if counts.get("SENT"):
        return "AWAITING_DELIVERY"
    if counts.get("DELIVERED") or counts.get("READ"):
        return "DELIVERED"
    return "SKIPPED" if counts.get("SKIPPED") else "PENDING"


_SEARCH_CAP = 5000  # contacts considered per recipient search
_STATES_PAGE = 500  # ids per ClickHouse call: they travel in the URL
_ALL = 10**9


async def dashboard_counts(broadcasts: list[Broadcast]) -> dict[str, dict]:
    """Derive recipient counts from strongest ClickHouse events; return empty counts during an
    outage."""
    if not broadcasts:
        return {}
    try:
        found = await reports.counts([b.id for b in broadcasts])
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse counts unavailable: %s", error)
        return {}
    return {b.id: reports.with_pending(found.get(b.id, {}), b.total) for b in broadcasts}


@asynccontextmanager
async def clickhouse_or_503(broadcast_id: str):
    try:
        yield
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("ClickHouse read for broadcast %s failed: %s", broadcast_id, error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This broadcast's report is temporarily unavailable; try again shortly",
        ) from error


async def upload_media(file: UploadFile) -> dict:
    """Upload one shared campaign attachment without sending any messages."""
    _require_sending_configured()
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    media_type = _MEDIA_TYPES.get(content_type)
    if media_type is None:
        raise HTTPException(400, "Upload a JPEG/PNG image, MP4/3GP video, or PDF document")
    kind, limit = media_type
    content = await file.read(limit + 1)
    if not content:
        raise HTTPException(400, "The attachment is empty")
    if len(content) > limit:
        raise HTTPException(413, f"{kind.capitalize()} attachments must be at most {limit // (1024 * 1024)} MB")
    filename = (file.filename or f"attachment.{kind}").replace("\\", "/").rsplit("/", 1)[-1]
    try:
        media_id = await whatsapp.upload_message_media(
            file_name=filename, file_type=content_type, content=content,
        )
    except whatsapp.MetaApiError as error:
        if error.code == 190 or error.status_code == 401:
            raise HTTPException(
                400, "Your WhatsApp access token has expired or is invalid. Update it in Settings.",
            ) from error
        raise HTTPException(
            400 if error.code and error.status_code < 500 else 502,
            detail=f"Attachment upload failed: {error.message}",
        ) from error
    return {"media_id": media_id, "media_type": kind, "filename": filename}


async def daily_allowance() -> dict:
    """Meta's daily messaging limit for the connected number, and how much of
    it OpenPing used in the last 24 hours, for the New broadcast page."""
    room = await allowance.check(settings.meta_phone_number_id, 0)
    return {
        "known": room.status != "unknown",
        "unlimited": room.status == "unlimited",
        "limit": room.limit,
        "used": room.used,
        "available": room.available,
    }


class BroadcastService:
    def __init__(
        self,
        repo: BroadcastRepository,
        contacts: ContactService,
        templates: TemplateService,
        uploads: UploadService,
        messages: MessageService,
    ):
        self.repo = repo
        self.contacts = contacts
        self.templates = templates
        self.uploads = uploads
        self.messages = messages

    async def scopes(self, ids: set[str]) -> dict[str, tuple]:
        """broadcast id -> (waba_id, phone_number_id), for matching webhook statuses."""
        return await self.repo.scopes(ids) if ids else {}

    async def owned(self, broadcast_id: str, owner_id: str) -> Broadcast:
        """Fetch a user-owned broadcast; another user's broadcast returns 404."""
        broadcast = await self.repo.get(broadcast_id)
        if broadcast is None or broadcast.owner_id != owner_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Broadcast not found"
            )
        return broadcast

    async def sendable_templates(self) -> list[dict]:
        """Approved templates with required variables derived from their stored components."""
        rows = await self.templates.list_approved(await self.templates.active_waba_id())
        templates = []
        for row in rows:
            reason = unsupported_reason(row.components)
            templates.append(
                {
                    "id": row.id,
                    "name": row.name,
                    "category": row.category,
                    "language": row.language,
                    "type": (row.components or {}).get("type") or "STANDARD",
                    "components": row.components,
                    "quality_score": row.quality_score,
                    # Listed either way, with the reason attached: silently hiding
                    # an approved template is how "why can't I send this?" starts.
                    "sendable": reason is None,
                    "reason": reason,
                    "variables": required_variables(row.components),
                }
            )
        return templates

    async def preview(self, body: BroadcastPreview) -> dict:
        """The exact components array one recipient would receive. Sends nothing."""
        template = await self.templates.get_scoped(body.template_id, await self.templates.active_waba_id())

        contact = None
        if body.contact_id is not None:
            contact = await self.contacts.get(body.contact_id)
            if contact is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found"
                )

        try:
            components = build_components(template.components, body.variables, contact)
        except MissingValue as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
            ) from error

        return {
            "template": template.name,
            "language": template.language,
            "to": phone_digits(contact.phone) if contact else None,
            "components": components,
        }

    async def _sendable_template(
        self, template_id: str, waba_id: str | None, variables: dict, columns=()
    ) -> Template:
        """Validate sendability and variables for both real and test sends; raise 4xx on rejection."""
        template = await self.templates.get_scoped(template_id, waba_id)

        if template.status != _SENDABLE_STATUS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"'{template.name}' is {template.status.replace('_', ' ').lower()}. "
                    "Only approved templates can be sent."
                ),
            )

        reason = unsupported_reason(template.components)
        if reason:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=reason)

        missing = missing_variables(template.components, variables, columns)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Fill in every variable first: {', '.join(missing)}",
            )
        return template

    async def _created_by(self, owner_id: str, key: str) -> dict | None:
        """The broadcast an earlier request with this Idempotency-Key created."""
        broadcast = await self.repo.find_by_request_key(owner_id, key)
        if broadcast is None:
            return None
        # ponytail: no request fingerprint. A reused key with a different body
        # still gets the first broadcast; compare the body if clients ever reuse keys.
        return {
            "message": f"Already created: '{broadcast.name}' to {broadcast.total} contacts",
            "broadcast": broadcast.model_dump(),
            "skipped": 0,
        }

    async def _opted_out_count(self, waba_id: str, upload_id: str | None, contact_ids: list[str],
                               *, marketing: bool) -> int:
        """How many of the upload's contacts (or of `contact_ids`) opted out."""
        opted = await self.contacts.opted_out_contact_ids(waba_id, marketing=marketing)
        if upload_id is None:
            return len(set(opted) & set(contact_ids))
        return sum([len(await audience.members(upload_id, opted[i:i + 10_000])) for i in range(0, len(opted), 10_000)])

    async def _selection_upload(self, owner_id: str, contact_ids: list[str]) -> tuple[Upload, list[Contact]]:
        """Represent hand-picked contacts as an upload, preserving contact.name; write its audience
        after creation is assured."""
        contacts = [c for c in await self.contacts.get_many(contact_ids) if phone_digits(c.phone)]
        if not contacts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="None of the selected contacts have a usable phone number",
            )
        upload = await self.uploads.add_uncommitted(Upload(
            file_name="Selected contacts", uploaded_by=owner_id, status="DONE", columns=["name"],
            rows_done=len(contacts), contacts=len(contacts),
        ))
        return upload, contacts

    async def _merged_upload(self, owner_id: str, upload_ids: list[str]) -> tuple[Upload, dict[str, dict]]:
        """Merge several finished uploads into one audience, each contact once (the oldest file's
        values win: ids are time-ordered). Only the fields every file has are kept, so a variable
        never comes up empty for someone. Like a hand-picked selection, its audience is written
        after creation is assured."""
        rows: dict[str, dict] = {}
        columns: set[str] | None = None
        names: list[str] = []
        for upload_id in sorted(upload_ids):  # same lock order everywhere, so two requests can't deadlock
            upload = await self.uploads.get_for_update(upload_id)
            if upload is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
            self._require_done(upload)
            names.append(upload.file_name)
            columns = set(upload.columns) if columns is None else columns & set(upload.columns)
            after = ""
            while ids := await audience.page(upload_id, after=after, limit=5_000):
                after = ids[-1]
                for contact_id, values in (await audience.fields(upload_id, ids)).items():
                    rows.setdefault(contact_id, values)
        merged = await self.uploads.add_uncommitted(Upload(
            file_name=" + ".join(names) if len(names) <= 3 else f"{names[0]} + {len(names) - 1} more files",
            uploaded_by=owner_id, status="DONE",
            columns=sorted(columns or {"name"}), rows_done=len(rows), contacts=len(rows),
        )) # ponytail: whole audience in memory, fine to ~100k contacts; page it if files get bigger
        return merged, rows

    @staticmethod
    def _require_done(upload: Upload) -> None:
        if upload.status != "DONE":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "IMPORTING": "This upload is still importing",
                    "EXPIRED": "This upload's contacts were cleared after its broadcasts finished; upload the file again",
                }.get(upload.status, "This upload failed to import"),
            )

    async def create(self, owner_id: str, body: BroadcastCreate, key: str | None) -> dict:
        if key and len(key) > 200:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Idempotency-Key is too long")
        if key and (earlier := await self._created_by(owner_id, key)):
            return earlier
        waba_id = await self.templates.active_waba_id()
        _require_sending_configured()

        selected: list[Contact] = []
        merged: dict[str, dict] = {}
        upload_ids = list(dict.fromkeys(body.upload_ids))
        single_id = body.upload_id or (upload_ids[0] if len(upload_ids) == 1 else None)
        if single_id is not None:
            # Locked until the broadcast is committed, so importer.cleanup can't
            # delete this upload's audience in between.
            upload = await self.uploads.get_for_update(single_id)
            if upload is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
            self._require_done(upload)
            columns = upload.columns
        elif upload_ids:
            try:
                upload, merged = await self._merged_upload(owner_id, upload_ids)
            except audience.RedisError as error:
                logger.warning("Redis unavailable merging uploads: %s", error)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="The contact list store (Redis) is unavailable; try again shortly",
                ) from error
            columns = upload.columns
        else:
            upload, columns = None, ["name"]
        template = await self._sendable_template(body.template_id, waba_id, body.variables, columns)
        if media_outlives_upload(template.components, body.scheduled_at, datetime.now(timezone.utc)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"A campaign with a file can be scheduled at most {MEDIA_SCHEDULE_DAYS} days ahead, "
                       "because Meta deletes uploaded files after 30 days.",
            )
        if upload is None:
            upload, selected = await self._selection_upload(owner_id, body.contact_ids)

        # Counted, not removed: the sender skips anyone opted out when it gets to
        # them, so a STOP after this moment counts too.
        try:
            skipped = await self._opted_out_count(
                waba_id, None if selected or merged else upload.id, [c.id for c in selected] or list(merged),
                marketing=template.category == "MARKETING")
        except audience.RedisError as error:
            logger.warning("Redis unavailable creating a broadcast: %s", error)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The contact list store (Redis) is unavailable; try again shortly",
            ) from error
        if skipped == upload.contacts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Every contact in this upload has opted out of broadcasts",
            )
        total = upload.contacts

        # Over the full daily limit: rejected unless the caller chose to skip whoever doesn't fit.
        # Over only today's remaining allowance: the sender waits or skips, as chosen.
        phone_number_id = settings.meta_phone_number_id
        room = await allowance.check(phone_number_id, total - skipped)
        if room.status == "over" and body.on_limit != "skip":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=room.message)

        # Capture attributes before commit expires them; later lazy loads would fail in this async
        # context.
        template_name = template.name

        broadcast = Broadcast(
            owner_id=owner_id,
            waba_id=waba_id,
            phone_number_id=settings.meta_phone_number_id or None,
            name=body.name,
            template_id=template.id,
            template_name=template.name,
            language=template.language,
            category=template.category,
            variables=body.variables,
            status="QUEUED",
            run_after=body.scheduled_at or utcnow(),
            upload_id=upload.id,
            on_limit=body.on_limit,
            # Meta only holds back marketing messages.
            retry_held_back=body.retry_held_back and template.category == "MARKETING",
            total=total,
            request_key=key,
        )
        self.repo.add(broadcast)
        try:
            await self.repo.flush()
        except IntegrityError:
            # The same key raced in from a second request and won.
            await self.repo.rollback()
            if key and (earlier := await self._created_by(owner_id, key)):
                return earlier
            raise
        if selected or merged:
            # ponytail: if the commit below fails, these keys stay with no upload
            # row to clean them up; small (a hand-picked list) and rare.
            rows = [(c.id, {"name": c.name}) for c in selected] or list(merged.items())
            for i in range(0, len(rows), 10_000):
                await audience.add(upload.id, rows[i:i + 10_000])

        await self.repo.commit()
        await self.repo.refresh(broadcast)

        # Nothing is sent from here: the broadcast's workflow waits for run_after, then sends.
        await start_broadcast(broadcast.id)
        logger.info(
            "Queued broadcast %s (%s) to %d contacts",
            broadcast.id,
            template_name,
            total,
        )

        message = (
            f"Scheduled '{template_name}' to {total} contacts"
            if body.scheduled_at
            else f"Sending '{template_name}' to {total} contacts"
        )
        if skipped:
            message += f" ({skipped} will be skipped: opted out)"
        if broadcast.retry_held_back:
            message += ". Anyone Meta holds back for its marketing limit gets it once more 24 hours later"
        if room.status in ("wait", "over") and body.on_limit == "skip":
            message += (f". Meta's daily limit has room for {room.available:,} now; "
                        "the rest will be skipped")
        elif room.status == "wait":
            message += f". It will wait for Meta's daily limit: {room.message}"
        elif room.status == "unknown":
            message += f". {room.message}"
        return {
            "message": message,
            "broadcast": broadcast.model_dump(),
            "skipped": skipped,
        }

    async def send_test(self, body: BroadcastTest) -> dict:
        """Send the real message to one contact. No broadcast row, no recipients."""
        waba_id = await self.templates.active_waba_id()
        _require_sending_configured()
        template = await self._sendable_template(body.template_id, waba_id, body.variables)

        contact = await self.contacts.get(body.contact_id) if body.contact_id else None
        if body.contact_id and contact is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Contact not found")
        to = phone_digits(contact.phone if contact else normalize_phone(None, body.phone))
        if not to:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Enter a phone number for the test",
            )
        if await self.contacts.opted_out(waba_id, [to], marketing=template.category == "MARKETING"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This contact has opted out of broadcasts",
            )

        try:
            variables = await with_sample_media(template, body.variables)
            components = build_components(template.components, variables, contact)
        except MissingValue as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
            ) from error

        try:
            response = await self.messages.send_template_now(
                settings.meta_phone_number_id,
                to=to,
                name=template.name,
                language=template.language,
                components=components,
                marketing=template.category == "MARKETING",
            )
        except SenderBusy:
            raise HTTPException(429, "The sender is busy. Try the test again shortly.") from None
        except whatsapp.MetaApiError as error:
            label = ERROR_LABELS.get(error.code)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Meta refused the test: {label or error.message}",
            ) from error

        messages = response.get("messages") if isinstance(response, dict) else None
        message_id = (
            messages[0].get("id")
            if isinstance(messages, list) and messages and isinstance(messages[0], dict) else None
        )
        if not message_id:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Meta returned no message ID; the send outcome is unknown. Check the recipient before retrying.",
            )
        return {"message": f"Test sent to {contact.name if contact else '+' + to}", "message_id": message_id}

    async def list_page(self, owner_id: str, offset: int, limit: int) -> tuple[list[Broadcast], int]:
        return await self.repo.list_page(owner_id, offset, limit)

    async def recipients(
        self, broadcast: Broadcast, *, limit: int, offset: int = 0, after_id: str = ""
    ) -> list[dict]:
        """A page of the broadcast's contacts, in send order, each with its status
        from ClickHouse. Contacts with no row yet are PENDING."""
        if broadcast.upload_id is None:
            return []
        # Use the retained audience to include PENDING contacts; after expiry, list contacts with
        # ClickHouse events.
        try:
            kept = await audience.exists(broadcast.upload_id)
            if kept:
                ids = await audience.page(broadcast.upload_id, after=after_id, offset=offset, limit=limit)
            else:
                ids = await reports.contact_ids(broadcast.id, after=after_id, offset=offset, limit=limit)
            fields = await audience.fields(broadcast.upload_id, ids) if kept else {}
        except audience.RedisError as error:
            raise RuntimeError(f"Redis: {error}") from error  # a 503, like ClickHouse
        return await self._recipient_rows(broadcast, ids, fields)

    async def _recipient_rows(self, broadcast: Broadcast, ids: list[str], fields: dict[str, dict]) -> list[dict]:
        if not ids:
            return []
        page = [(fields.get(c.id), c) for c in await self.contacts.get_many(ids)]
        found = await reports.states(broadcast.id, [contact.id for _, contact in page])
        pending = {"status": "PENDING", "message_id": None, "error_code": None, "error": None, "updated_at": None,
                   "sent_at": None}
        return [
            {
                "id": contact.id,
                "contact_id": contact.id,
                "name": (fields or {}).get("name") or contact.name,
                "phone": phone_digits(contact.phone),
                **found.get(contact.id, pending),
            }
            for fields, contact in page
        ]

    async def recipient_page(
        self, broadcast: Broadcast, counts: dict[str, int], *, limit: int, offset: int = 0,
        status: str | None = None, q: str | None = None,
    ) -> tuple[list[dict], int]:
        """A page of recipients with `status` and/or a name or number containing `q`, and how many
        match. Contacts leave Redis when the audience expires, so PENDING ones can't be listed then."""
        if broadcast.upload_id is None:
            return [], 0
        try:
            kept = await audience.exists(broadcast.upload_id)
            if not status and not q:
                total = broadcast.total if kept else sum(n for name, n in counts.items() if name != "PENDING")
                return await self.recipients(broadcast, limit=limit, offset=offset), total
            if q:
                ids = await self._ids_matching(broadcast, q, status, kept)
                total, ids = len(ids), ids[offset:offset + limit]
            elif status == "PENDING":
                ids = await self._pending_ids(broadcast) if kept else []
                total, ids = len(ids), ids[offset:offset + limit]
            else:
                ids = await reports.contact_ids_in_state(broadcast.id, status, offset=offset, limit=limit)
                total = counts.get(status, 0)
            fields = await audience.fields(broadcast.upload_id, ids) if kept else {}
        except audience.RedisError as error:
            raise RuntimeError(f"Redis: {error}") from error  # a 503, like ClickHouse
        return await self._recipient_rows(broadcast, ids, fields), total

    async def _ids_matching(self, broadcast: Broadcast, q: str, status: str | None, kept: bool) -> list[str]:
        # ponytail: searches the contact's own name, not a name only in the file, and stops at
        # _SEARCH_CAP matches across all contacts; add a recipients table if that proves too coarse.
        ids = await self.contacts.ids_matching(q, limit=_SEARCH_CAP)
        if kept:
            ids = await audience.members(broadcast.upload_id, ids)
        if kept and not status:
            return ids
        found: dict[str, dict] = {}
        for start in range(0, len(ids), _STATES_PAGE):
            found |= await reports.states(broadcast.id, ids[start:start + _STATES_PAGE])
        if not kept:
            ids = [i for i in ids if i in found]
        return [i for i in ids if not status or found.get(i, {"status": "PENDING"})["status"] == status]

    async def _pending_ids(self, broadcast: Broadcast) -> list[str]:
        # ponytail: holds every id in memory, only while this filter is open; fine up to a few hundred thousand recipients.
        everyone = await audience.page(broadcast.upload_id, limit=_ALL)
        started = await reports.contact_ids(broadcast.id, limit=_ALL)
        ranked_zero = await reports.contact_ids_in_state(broadcast.id, "PENDING", limit=_ALL)
        return sorted(set(everyone) - set(started) | set(ranked_zero))

    async def _set_status(self, owner_id: str, broadcast_id: str, new_status: str, allowed: tuple[str, ...]) -> dict:
        """Conditionally pause/cancel, then tell the broadcast's workflow; sending stops after the
        current chunk."""
        broadcast = await self.owned(broadcast_id, owner_id)
        values = {"status": new_status, "status_reason": None, "pause_code": None, "updated_at": utcnow()}
        if new_status == "CANCELLED":
            values["completed_at"] = utcnow()
        if not await self.repo.set_status_if(broadcast_id, allowed, values):
            await self.repo.refresh(broadcast)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A {broadcast.status.lower()} broadcast cannot be {new_status.lower()}",
            )
        # The row already shows it; the workflow stops after its current chunk.
        await signal_broadcast(broadcast_id, "pause" if new_status == "PAUSED" else "cancel")
        return {"message": f"Broadcast {new_status.lower()}", "status": new_status}

    async def pause(self, owner_id: str, broadcast_id: str) -> dict:
        return await self._set_status(owner_id, broadcast_id, "PAUSED", _PAUSABLE)

    async def cancel(self, owner_id: str, broadcast_id: str) -> dict:
        return await self._set_status(owner_id, broadcast_id, "CANCELLED", _CANCELLABLE)

    async def retry(self, owner_id: str, broadcast_id: str, include_unknown: bool = False) -> dict:
        """Resume retries and untaken contacts; only include_unknown explicitly permits resending
        uncertain outcomes."""
        broadcast = await self.owned(broadcast_id, owner_id)
        _require_sending_configured()

        if broadcast.status == "SENDING":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This broadcast is already sending",
            )
        if broadcast.status == "CANCELLED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A cancelled broadcast cannot be resumed",
            )
        if broadcast.upload_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This broadcast is from before uploads and can't be resumed; create a new one",
            )

        released = 0
        if include_unknown:
            async with clickhouse_or_503(broadcast_id):
                unknown = await reports.unknown_contacts(broadcast_id, limit=broadcast.total or 1)
            if unknown:
                await self.repo.release_for_retry(broadcast_id, unknown)
                released = len(unknown)
        await self.repo.refresh(broadcast)

        upload = await self.uploads.get(broadcast.upload_id)
        if upload is None or upload.status != "DONE":
            await self.repo.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This broadcast's contact list was cleared after it finished; upload the file again "
                "and create a new broadcast",
            )
        try:
            remaining = len(broadcast.retry) + await audience.count_after(broadcast.upload_id, broadcast.taken_through)
        except audience.RedisError as error:
            await self.repo.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The contact list store (Redis) is unavailable; try again shortly",
            ) from error
        if not remaining and not broadcast.in_flight:
            await self.repo.rollback()
            return {"message": "Every recipient has already been sent to", "queued": 0}

        broadcast.status, broadcast.status_reason, broadcast.pause_code = "QUEUED", None, None
        broadcast.run_after = utcnow()
        broadcast.updated_at = utcnow()
        self.repo.add(broadcast)
        await self.repo.commit()
        if not await start_broadcast(broadcast_id, resume=True):
            # A paused workflow only wakes on this signal; the minute sweep resends it, but not at once.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Sending is unavailable right now; press Resume again in a moment",
            )

        message = f"Resuming {remaining} recipients"
        if released:
            message += f", including {released} whose outcome was never recorded"
        return {"message": message, "queued": remaining, "released": released}


def broadcast_service_for(session: AsyncSession, messages: MessageService | None = None) -> BroadcastService:
    """Every repository on one session, so they share its transaction. Workers call this directly."""
    return BroadcastService(
        BroadcastRepository(session),
        ContactService(ContactRepository(session)),
        TemplateService(TemplateRepository(session)),
        UploadService(UploadRepository(session)),
        messages or MessageService(),
    )


def get_broadcast_service(
    session: AsyncSession = Depends(get_session),
    messages: MessageService = Depends(get_message_service),
) -> BroadcastService:
    # FastAPI caches get_session per request, so this is the request's one session.
    return broadcast_service_for(session, messages)
