"""Incrementally index retained broadcast provider IDs without rewriting history."""
import json

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.analytics import clickhouse
from modules.broadcasts.model import Broadcast
from modules.db.session import engine
from modules.inbox.model import ProviderRoute, RouteBackfill
from modules.inbox.service import stable


async def tick():
    async with AsyncSession(engine, expire_on_commit=False) as session:
        await session.execute(insert(RouteBackfill).values(id=1, through_broadcast=0, broadcast_id=0,
            contact_id=0, wamid="", done=False).on_conflict_do_nothing())
        cursor = (await session.exec(select(RouteBackfill).where(RouteBackfill.id == 1).with_for_update())).one()
        if cursor.done:
            return
        if cursor.through_broadcast == 0:
            cursor.through_broadcast = (await session.exec(select(func.max(Broadcast.id)))).one() or 0
        rows = await clickhouse.execute(
            "SELECT broadcast_id, contact_id, assumeNotNull(message_id) AS wamid, phone_number_id, min(received_ts) AS created_at "
            "FROM message_events WHERE broadcast_id > 0 AND broadcast_id <= {through:UInt64} "
            "AND message_id IS NOT NULL AND phone_number_id != '' AND received_ts > now() - INTERVAL 13 MONTH "
            "AND (broadcast_id, contact_id, ifNull(message_id, '')) > ({b:UInt64}, {c:UInt64}, {m:String}) "
            "GROUP BY broadcast_id, contact_id, message_id, phone_number_id "
            "ORDER BY broadcast_id, contact_id, wamid LIMIT 500 FORMAT JSONEachRow",
            params={"through": cursor.through_broadcast, "b": cursor.broadcast_id, "c": cursor.contact_id, "m": cursor.wamid})
        rows = list(map(json.loads, rows.splitlines()))
        if not rows:
            cursor.done = True
        else:
            owners = dict((await session.exec(select(Broadcast.id, Broadcast.waba_id).where(
                Broadcast.id.in_({r["broadcast_id"] for r in rows})))).all())
            from datetime import datetime, timezone
            values = [{"id": stable("route", owners[r["broadcast_id"]], r["phone_number_id"], r["wamid"]),
                "waba_id": owners[r["broadcast_id"]], "phone_number_id": r["phone_number_id"], "wamid": r["wamid"],
                "broadcast_id": r["broadcast_id"], "contact_id": r["contact_id"],
                "created_at": datetime.fromisoformat(r["created_at"]).replace(tzinfo=timezone.utc)}
                for r in rows if owners.get(r["broadcast_id"])]
            if values:
                await session.execute(insert(ProviderRoute).values(values).on_conflict_do_nothing())
            last = rows[-1]
            cursor.broadcast_id, cursor.contact_id, cursor.wamid = last["broadcast_id"], last["contact_id"], last["wamid"]
        session.add(cursor)
        await session.commit()
