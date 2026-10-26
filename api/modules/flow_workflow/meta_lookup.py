"""What the builder's pickers list from Meta: the account's WhatsApp Flows, and the catalogs
connected to it with their products. Read live from the Graph API, never stored."""

import json

from fastapi import HTTPException
from sqlmodel.ext.asyncio.session import AsyncSession

from modules.environment_variable_settings import settings
from modules.inbox.service import active_scope
from modules.whatsapp import client as whatsapp
from modules.whatsapp.connection import uses_environment


async def _scope(session: AsyncSession) -> tuple[str, str]:
    waba, _, connection = await active_scope(session)
    token = connection.access_token if connection and not uses_environment() else settings.meta_access_token
    if not (waba and token):
        raise HTTPException(409, "Connect WhatsApp first")
    return waba, token


async def _get(path: str, token: str, **params) -> dict:
    try:
        return await whatsapp._request("GET", path, params=params, access_token=token)
    except whatsapp.MetaApiError as error:
        raise HTTPException(502, f"WhatsApp: {error.message}") from error


async def whatsapp_flows(session: AsyncSession) -> list[dict]:
    waba, token = await _scope(session)
    data = await _get(f"{waba}/flows", token, fields="id,name,status", limit=100)
    return [{"id": f["id"], "name": f.get("name", ""), "status": f.get("status", "")} for f in data.get("data", [])]


async def catalogs(session: AsyncSession) -> list[dict]:
    waba, token = await _scope(session)
    data = await _get(f"{waba}/product_catalogs", token, fields="id,name,product_count")
    return [{"id": c["id"], "name": c.get("name", ""), "product_count": c.get("product_count")} for c in data.get("data", [])]


async def products(session: AsyncSession, catalog_id: str, q: str = "") -> list[dict]:
    _, token = await _scope(session)
    params: dict = {"fields": "retailer_id,name,price,image_url,availability", "limit": 100}
    if q.strip():
        params["filter"] = json.dumps({"name": {"i_contains": q.strip()}})
    data = await _get(f"{catalog_id}/products", token, **params)
    return [{"retailer_id": p.get("retailer_id", ""), "name": p.get("name", ""), "price": p.get("price", ""),
             "image_url": p.get("image_url", ""), "availability": p.get("availability", "")}
            for p in data.get("data", []) if p.get("retailer_id")]
