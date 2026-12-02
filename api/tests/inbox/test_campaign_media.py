"""A campaign's header file shows in the thread instead of "[image]": an uploaded one is fetched
back from Meta once per campaign, a template sample is shown from Meta's link. Offline.

    uv run python -m tests.inbox.test_campaign_media
"""

import asyncio
import json
from types import SimpleNamespace

from app.core import clickhouse
from app.services import inbox

B1, B2, B3, B4 = (f"00000000-0000-0000-0000-00000000000{i}" for i in range(1, 5))
SENT = "[image]\n\nHello there"
ROWS = [(B1, "u1", "Uploaded", "123456", "flyer.jpg", "IMAGE", None),
        (B2, "u1", "Sample", None, None, "IMAGE", "https://scontent.whatsapp.net/v/x.jpg"),
        (B3, "u1", "Text", None, None, "TEXT", None),
        (B4, "u1", "Handle only", None, None, "IMAGE", "4::aGVsbG8=")]


class Repo:
    assets, commits = {}, 0

    def __init__(self, _session):
        pass

    async def recent_broadcasts(self, *_):
        return ROWS

    async def get_asset(self, asset_id):
        return self.assets.get(asset_id)

    async def add_asset_once(self, asset):
        self.assets.setdefault(asset.id, asset)

    async def commit(self):
        Repo.commits += 1


async def answer(_sql, **_kwargs):
    return "".join(json.dumps({"broadcast_id": b, "sent_text": SENT, "sent_at": "2026-12-02 07:00:00", "state": 12}) + "\n"
                   for b, *_ in ROWS)


async def main():
    inbox.InboxRepository, clickhouse.execute = Repo, answer
    c = SimpleNamespace(contact_id="ct", waba_id="w", phone_number_id="n")
    by = {m["broadcast_id"]: m for m in await inbox.broadcast_messages(None, c, "u1")}

    uploaded = by[B1]["media"]
    assert uploaded["kind"] == "image" and uploaded["state"] == "PENDING" and uploaded["filename"] == "flyer.jpg"
    (asset,) = Repo.assets.values()
    assert (asset.id, asset.provider_id, asset.waba_id, asset.phone_number_id) == (uploaded["id"], "123456", "w", "n")
    assert by[B1]["text"] == "Hello there", "the picture replaces the [image] line"
    assert by[B2]["media"] == {"kind": "image", "url": "https://scontent.whatsapp.net/v/x.jpg", "filename": "image", "state": "READY"}
    assert by[B2]["text"] == "Hello there"
    assert by[B3]["media"] is None and by[B4]["media"] is None and by[B4]["text"] == SENT, "no file to show: text as sent"

    await inbox.broadcast_messages(None, c, "u1")
    assert len(Repo.assets) == 1 and Repo.commits == 1, "one asset per campaign, added once"
    print("ok   campaign header files show in the thread")


if __name__ == "__main__":
    asyncio.run(main())
