"""Every table's ID: a UUID, stored as PostgreSQL uuid and handled as its string everywhere else
(JSON, Redis, ClickHouse, Temporal). Version 7, so IDs sort by creation time."""

import os
import time
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator
from sqlalchemy import Uuid, text
from sqlmodel import Field

UUID_TYPE = Uuid(as_uuid=False)

# A request's ID: 422 instead of a database error for one that isn't a UUID.
Id = Annotated[str, AfterValidator(lambda value: str(UUID(value)))]


_last = [0, 0]  # milliseconds and counter of the previous ID


def new_id() -> str:
    """UUIDv7 (RFC 9562): 48-bit Unix milliseconds, a 12-bit counter, random bits. The counter
    keeps a process's IDs in creation order within a millisecond, as integer IDs were.
    Python 3.12 has no uuid7."""
    ms, rand = time.time_ns() // 1_000_000, int.from_bytes(os.urandom(8))
    if ms <= _last[0] and _last[1] < 0xFFF:
        ms, counter = _last[0], _last[1] + 1
    else:
        ms, counter = max(ms, _last[0] + (_last[1] >= 0xFFF)), rand >> 56  # a random start leaves room to count
    _last[:] = ms, counter
    return str(UUID(int=ms << 80 | 0x7 << 76 | counter << 64 | 0b10 << 62 | rand & (1 << 62) - 1))


def id_field():
    # Core inserts (bulk) skip default_factory, and raw SQL skips both.
    return Field(default_factory=new_id, primary_key=True, sa_type=UUID_TYPE,
                 sa_column_kwargs={"default": new_id, "server_default": text("gen_random_uuid()")})


def ref(table: str, **kwargs):
    """A column holding another table's ID."""
    return Field(foreign_key=f"{table}.id", sa_type=UUID_TYPE, **kwargs)


if __name__ == "__main__":
    first = new_id()
    time.sleep(0.002)
    second = new_id()
    assert UUID(first).version == 7 and UUID(first).variant == "specified in RFC 4122", first
    assert first < second, "later IDs sort after earlier ones"
    burst = [new_id() for _ in range(20_000)]  # many per millisecond, past the counter's 4096
    assert burst == sorted(burst) and len(set(burst)) == len(burst), "same-millisecond IDs keep creation order"
    print("ids: version 7, in creation order")
