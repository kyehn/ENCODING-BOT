from pyrogram import idle

from . import LOGGER, app


async def main():
    await app.start()
    LOGGER.info("Bot started! (logs are written to stdout / extras/logs.txt)")
    await idle()
    await app.stop()


app.loop.run_until_complete(main())
