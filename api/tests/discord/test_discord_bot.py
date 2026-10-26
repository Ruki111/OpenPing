"""Discord bot lifecycle checks. No Discord connection."""

import asyncio
from unittest.mock import patch

import discord

from modules.discord_bot import bot as discord_bot
from modules.environment_variable_settings import settings
from modules.environment_variable_settings.settings import Settings


class FakeBot:
    def __init__(self, failure: BaseException | None):
        self.failure = failure
        self.closed = False

    async def start(self, token: str):
        if self.failure is None:
            await asyncio.Event().wait()
        raise self.failure

    def is_closed(self) -> bool:
        return self.closed

    async def close(self):
        self.closed = True


def fake_bots(*failures):
    created = []
    queue = list(failures)

    def create():
        created.append(FakeBot(queue.pop(0)))
        return created[-1]

    return created, create


async def run():
    config = dict(_env_file=None, jwt_secret_key="test-secret-for-configuration-only")
    assert Settings(**config, discord_guild_ids="123, 456,").discord_guild_ids == [123, 456]
    assert Settings(**config, discord_guild_ids="").discord_guild_ids == []

    # Off without a token: returns without building a bot.
    created, create = fake_bots()
    with patch.object(settings, "discord_token", ""), patch.object(discord_bot, "create_bot", create):
        await asyncio.wait_for(discord_bot.run_forever(), 1)
    assert created == []

    with patch.object(settings, "discord_token", "token"), patch.object(discord_bot, "RETRY_SECONDS", 0):
        # A crash reconnects with a fresh bot; a rejected token stops for good.
        created, create = fake_bots(RuntimeError("gateway dropped"), discord.LoginFailure("bad token"))
        with patch.object(discord_bot, "create_bot", create):
            await asyncio.wait_for(discord_bot.run_forever(), 1)
        assert len(created) == 2 and all(bot.closed for bot in created)

        # API shutdown cancels the task and closes the connection.
        created, create = fake_bots(None)
        with patch.object(discord_bot, "create_bot", create):
            task = asyncio.create_task(discord_bot.run_forever())
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
                raise AssertionError("run_forever swallowed the cancellation")
            except asyncio.CancelledError:
                pass
        assert len(created) == 1 and created[0].closed

    # The real bot registers /ping.
    with patch.object(settings, "discord_guild_ids", [123]):
        bot = discord_bot.create_bot()
    assert [command.name for command in bot.pending_application_commands] == ["ping"]
    assert bot.debug_guilds == [123]
    print("Discord bot: all checks passed (offline)")


if __name__ == "__main__":
    asyncio.run(run())
