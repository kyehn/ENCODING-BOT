from pyrogram import Client
from pyrogram.types import Message

from ... import LOGGER
from .access_db import db


async def AddUserToDatabase(bot: Client, cmd: Message):
    if not await db.is_user_exist(cmd.from_user.id):
        await db.add_user(cmd.from_user.id)
        LOGGER.info("New user: %s (id=%s)", cmd.from_user.first_name, cmd.from_user.id)
