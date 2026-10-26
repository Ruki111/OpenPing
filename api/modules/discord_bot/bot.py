import asyncio
import logging

import discord

from modules.discord_bot.commands import General
from modules.environment_variable_settings import settings

logger = logging.getLogger(__name__)

RETRY_SECONDS = 30


def create_bot() -> discord.Bot:
    # Default intents only: no privileged intents (message content, members) until a feature needs them.
    bot = discord.Bot(intents=discord.Intents.default(), debug_guilds=settings.discord_guild_ids or None)

    @bot.event
    async def on_ready():
        logger.info("Discord bot logged in as %s in %d servers", bot.user, len(bot.guilds))

    bot.add_cog(General(bot))
    return bot


async def run_forever() -> None:
    """Keep the Discord bot connected while the API runs. Off unless DISCORD_TOKEN is set."""
    if not settings.discord_token:
        logger.info("DISCORD_TOKEN is not set; Discord bot is off")
        return
    while True:
        bot = create_bot()
        try:
            await bot.start(settings.discord_token)
        except asyncio.CancelledError:
            raise
        except discord.LoginFailure:
            # Retrying cannot fix a wrong token.
            logger.error("Discord rejected DISCORD_TOKEN; Discord bot is off")
            return
        except Exception:
            logger.exception("Discord bot stopped; reconnecting in %d s", RETRY_SECONDS)
        finally:
            if not bot.is_closed():
                await bot.close()
        await asyncio.sleep(RETRY_SECONDS)
