import asyncio

from pyrogram import Client, filters

from .. import MAX_QUEUE, data, pending_quality_videos
from ..utils.database.add_user import AddUserToDatabase
from ..utils.existing_quality import build_quality_menu
from ..utils.helper import check_chat
from ..utils.tasks import _spawn, _start_next_download


@Client.on_message(filters.command("dl"))
async def encode_video(app, message):
    c = await check_chat(message)
    if not c:
        return
    await AddUserToDatabase(app, message)

    # Check if replying to a file or file is attached
    target = None
    if message.reply_to_message and (message.reply_to_message.video or message.reply_to_message.document):
        target = message.reply_to_message
    elif message.video or message.document:
        target = message
    else:
        await message.reply("Please reply to a video or document, or attach one with the command.")
        return

    # If the video has alternative quality versions, offer a choice
    if target.video and target.alternative_videos:
        alt_videos = target.alternative_videos
        msg_uid = f"{message.chat.id}_{target.id}"
        pending_quality_videos[msg_uid] = {
            "chat_id": message.chat.id,
            "target_message_id": target.id,
            "cmd_chat_id": message.chat.id,
            "cmd_message_id": message.id,
            "user_id": message.from_user.id,
        }
        keyboard = build_quality_menu(alt_videos, msg_uid)
        await message.reply(
            "📹 This video has multiple quality versions available.\nChoose an option:",
            reply_markup=keyboard,
        )
        return

    if len(data) >= MAX_QUEUE:
        await message.reply(f"⚠️ Queue is full ({MAX_QUEUE}). Please wait for it to drain.")
        return

    data.append(message)
    if len(data) == 1:
        _spawn(_start_next_download())
    else:
        await message.reply("📔 Waiting for queue...")
    await asyncio.sleep(1)


@Client.on_message(filters.command("af"))
async def audio_features(app, message):
    c = await check_chat(message)
    if not c:
        return
    await AddUserToDatabase(app, message)

    # Check if replying to a file or file is attached
    if not (
        message.reply_to_message and (message.reply_to_message.video or message.reply_to_message.document)
    ) and not (message.video or message.document):
        await message.reply("Please reply to a video or document, or attach one with the command.")
        return

    if len(data) >= MAX_QUEUE:
        await message.reply(f"⚠️ Queue is full ({MAX_QUEUE}). Please wait for it to drain.")
        return

    data.append(message)
    if len(data) == 1:
        _spawn(_start_next_download())
    else:
        await message.reply("📔 Waiting for queue...")
    await asyncio.sleep(1)


@Client.on_message(filters.command("ddl"))
async def url_encode(app, message):
    c = await check_chat(message)
    if not c:
        return
    await AddUserToDatabase(app, message)
    data.append(message)
    if len(message.text.split()) == 1:
        await message.reply_text("Usage: /ddl [url] | [filename]")
        data.remove(message)
        return
    if len(data) == 1:
        _spawn(_start_next_download())
    else:
        await message.reply("📔 Waiting for queue...")
    await asyncio.sleep(1)


@Client.on_message(filters.command("batch"))
async def batch_encode(app, message):
    c = await check_chat(message)
    if not c:
        return
    await AddUserToDatabase(app, message)
    data.append(message)
    if len(message.text.split()) == 1:
        await message.reply_text("Usage: /batch [url]")
        data.remove(message)
        return
    if len(data) == 1:
        _spawn(_start_next_download())
    else:
        await message.reply("📔 Waiting for queue...")
    await asyncio.sleep(1)
