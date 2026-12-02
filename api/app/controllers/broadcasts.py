import csv
import io

from fastapi import HTTPException, Request, Response, UploadFile, status

from app.services import broadcasts
from app.schemas.broadcasts import BroadcastCreate, BroadcastPreview, BroadcastTest
from app.services.broadcasts import (
    BroadcastService,
    clickhouse_or_503,
    delivery_outcome,
    error_label,
)
from app.dependencies import current_user_id

# Contacts per ClickHouse lookup when exporting; their ids go in the URL.
_EXPORT_PAGE = 1000


async def upload_media(file: UploadFile) -> dict:
    return await broadcasts.upload_media(file)


async def daily_allowance() -> dict:
    return await broadcasts.daily_allowance()


async def list_sendable_templates(request: Request, service: BroadcastService) -> dict:
    return {"templates": await service.sendable_templates()}


async def preview_broadcast(request: Request, body: BroadcastPreview, service: BroadcastService) -> dict:
    return await service.preview(body)


async def create_broadcast(request: Request, body: BroadcastCreate, service: BroadcastService) -> dict:
    return await service.create(current_user_id(request), body, request.headers.get("Idempotency-Key") or None)


async def send_test(request: Request, body: BroadcastTest, service: BroadcastService) -> dict:
    return await service.send_test(body)


async def list_broadcasts(request: Request, service: BroadcastService, limit: int = 20, offset: int = 0) -> dict:
    rows, total = await service.list_page(current_user_id(request), offset, limit)
    counts = await broadcasts.dashboard_counts(rows)
    return {
        "broadcasts": [
            {
                **row.model_dump(),
                "counts": counts.get(row.id, {}),
                "delivery_outcome": delivery_outcome(counts.get(row.id, {})),
            }
            for row in rows
        ],
        "total": total,
    }


async def get_broadcast(
    request: Request, broadcast_id: str, service: BroadcastService, limit: int = 100, offset: int = 0,
    recipient_status: str | None = None, q: str | None = None,
) -> dict:
    broadcast = await service.owned(broadcast_id, current_user_id(request))
    counts = (await broadcasts.dashboard_counts([broadcast])).get(broadcast_id)
    if counts is None:  # ClickHouse is down
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="This broadcast's report is temporarily unavailable; try again shortly",
        )
    async with clickhouse_or_503(broadcast_id):
        recipients, recipients_total = await service.recipient_page(
            broadcast, counts, limit=limit, offset=offset, status=recipient_status, q=(q or "").strip() or None
        )
    return {
        "broadcast": broadcast.model_dump(),
        "counts": counts,
        "delivery_outcome": delivery_outcome(counts),
        "recipients": [{**row, "error_label": error_label(row)} for row in recipients],
        "recipients_total": recipients_total,
        "template_components": template.components if (template := await service.templates.get(broadcast.template_id)) else None,
    }


async def broadcast_report(request: Request, broadcast_id: str, service: BroadcastService) -> dict:
    """Count each recipient's strongest ClickHouse event using GET /broadcasts/{id} keys; 503 if
    unavailable."""
    broadcast = await service.owned(broadcast_id, current_user_id(request))
    async with clickhouse_or_503(broadcast_id):
        found = await broadcasts.reports.counts([broadcast.id])
        counts = broadcasts.reports.with_pending(found.get(broadcast.id, {}), broadcast.total)
    return {
        "broadcast_id": broadcast_id,
        "total": broadcast.total,
        "counts": counts,
        "delivery_outcome": delivery_outcome(counts),
        # Cumulative: DELIVERED excludes recipients who went on to READ.
        "delivered_total": counts.get("DELIVERED", 0) + counts.get("READ", 0),
        "read_total": counts.get("READ", 0),
    }


async def export_broadcast(request: Request, broadcast_id: str, service: BroadcastService) -> Response:
    """Export all recipients as CSV; currently built in memory (~10 MB per 100k recipients)."""
    broadcast = await service.owned(broadcast_id, current_user_id(request))
    async with clickhouse_or_503(broadcast_id):
        rows = []
        while page := await service.recipients(
            broadcast, limit=_EXPORT_PAGE, after_id=rows[-1]["contact_id"] if rows else ""
        ):
            rows += page

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["phone", "name", "status", "reason", "message_id", "error_code", "error", "updated_at"]
    )
    for row in rows:
        updated_at = row["updated_at"]
        writer.writerow(
            [
                row["phone"],
                row["name"] or "",
                # A send cut off mid-call: Meta may or may not have it.
                "UNKNOWN" if row["status"] == "IN_FLIGHT" else row["status"],
                error_label(row) or "",
                row["message_id"] or "",
                row["error_code"] if row["error_code"] is not None else "",
                row["error"] or "",
                updated_at or "",
            ]
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="broadcast-{broadcast_id}.csv"'
        },
    )


async def pause_broadcast(request: Request, broadcast_id: str, service: BroadcastService) -> dict:
    return await service.pause(current_user_id(request), broadcast_id)


async def cancel_broadcast(request: Request, broadcast_id: str, service: BroadcastService) -> dict:
    return await service.cancel(current_user_id(request), broadcast_id)


async def retry_broadcast(
    request: Request, broadcast_id: str, service: BroadcastService, include_unknown: bool = False
) -> dict:
    return await service.retry(current_user_id(request), broadcast_id, include_unknown)
