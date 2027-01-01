import html
import os
from urllib.parse import unquote_plus

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .. import allow_others, data, owner
from ..utils.database.add_user import AddUserToDatabase
from ..utils.helper import check_chat
from ..utils.tasks import cancel_all_tasks


async def get_title(i):
    try:
        if data[i].video:
            return html.escape(data[i].video.file_name)
        if data[i].document:
            return html.escape(data[i].document.file_name)
        url = data[i].command[1]
        return html.escape(str(unquote_plus(os.path.basename(url))))
    except Exception:
        return None


def map(pos):
    if pos == 0:
        if len(data) > 1:
            button = [[InlineKeyboardButton(text="Next", callback_data="queue+1")]]
        else:
            button = [[InlineKeyboardButton(text="No Other Task", callback_data="queue+-1")]]
    else:
        button = [
            [
                InlineKeyboardButton(text="Previous", callback_data=f"queue+{pos - 1}"),
                InlineKeyboardButton(text="Next", callback_data=f"queue+{pos + 1}"),
            ],
        ]
    return button


async def queue_answer(app, callback_query):
    # Queue contents (filenames) are private: only owner / allowed users
    if callback_query.from_user.id not in owner and not allow_others:
        await callback_query.answer("Not authorized", show_alert=True)
        return
    _chatid = callback_query.from_user.id
    _messageid = callback_query.message.id
    pos = int(callback_query.data.split("+")[1])
    if pos == -1:
        await callback_query.answer("no task", show_alert=True)
        return
    taskpos = pos + 1
    size = len(data)
    tasktitle = await get_title(pos) or "Unknown file"
    await callback_query.edit_message_text(
        f"<b>{taskpos} of {size}</b>:\n\n{tasktitle}", reply_markup=InlineKeyboardMarkup(map(pos))
    )


@Client.on_message(filters.command(["queue"]))
async def queue_message(app, message):
    c = await check_chat(message)
    if not c:
        return
    await AddUserToDatabase(app, message)
    msg = await message.reply_text("Wait Checking...")
    size = len(data)
    if size >= 1:
        for i in range(1, size):
            pos = i - 1
            taskpos = i
            tasktitle = await get_title(pos) or "Unknown file"
            await msg.edit(
                text=f"<b>{taskpos} of {size}</b>:\n\n{tasktitle}", reply_markup=InlineKeyboardMarkup(map(pos))
            )
    else:
        await msg.edit("🥱 No Active Encodes.")


@Client.on_message(filters.command(["clear", "clean"]))
async def clear(app, message):
    # Destructive: stays owner-only even when ALLOW_OTHERS is enabled
    c = await check_chat(message, owner_only=True)
    if not c:
        return
    await AddUserToDatabase(app, message)
    if not data:
        await message.reply("🥱 No Active Encodes.")
        return
    cancel_all_tasks()
    await message.reply("Purged all tasks!")
