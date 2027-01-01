import asyncio
import os
import time

from ... import active_tasks, app, download_dir, upload_progress
from ..database.access_db import db
from ..display_progress import progress_for_pyrogram
from ..encoding import get_duration, get_thumbnail, get_width_height
from ..message_meta import _get_forward_source, _get_original_caption, _get_video_name_no_ext


def _upload_progress_cb(uid):
    """Wrap progress_for_pyrogram and mirror the percentage into upload_progress
    so /status can show the upload phase with real numbers.
    """

    async def cb(current, total, ud_type, message, start):
        try:
            if total:
                upload_progress[uid] = min(100, current * 100 / total)
        except Exception:
            pass
        await progress_for_pyrogram(current, total, ud_type, message, start)

    return cb


def _build_caption(message):
    """Build the final caption for the encoded video."""
    parts = []

    orig_caption = _get_original_caption(message)
    if orig_caption:
        parts.append(orig_caption)

    video_name = _get_video_name_no_ext(message)
    if video_name:
        _, source_link = _get_forward_source(message)
        if source_link:
            parts.append(f'\U0001f4f9 <a href="{source_link}">{video_name}</a>')
        else:
            parts.append(f"\U0001f4f9 {video_name}")

    return "\n".join(parts) if parts else None


async def upload_to_tg(new_file, message, msg):
    c_time = time.time()
    uid = f"{message.chat.id}_{message.id}"
    task = active_tasks.get(uid)
    if task:
        task["phase"] = "uploading"

    duration = await asyncio.to_thread(get_duration, new_file) or 0

    custom_thumb = await db.get_thumbnail(message.from_user.id)
    if custom_thumb:
        thumb = await app.download_media(
            custom_thumb,
            file_name=os.path.join(download_dir, str(time.time()) + ".jpg"),
        )
    else:
        thumb = await asyncio.to_thread(get_thumbnail, new_file, download_dir, duration / 4)

    width, height = await asyncio.to_thread(get_width_height, new_file)
    width = width or 1280
    height = height or 720

    caption = _build_caption(message)

    if await db.get_upload_as_doc(message.from_user.id) is True:
        link = await upload_doc(message, msg, c_time, caption, new_file, uid)
    else:
        link = await upload_video(
            message,
            msg,
            new_file,
            caption,
            c_time,
            thumb=thumb,
            duration=duration,
            width=width,
            height=height,
            uid=uid,
        )

    if thumb and os.path.isfile(thumb):
        # Remove both the downloaded custom thumb and the auto-generated
        # one — otherwise every task leaks a .jpg in download_dir.
        try:
            os.remove(thumb)
        except Exception:
            pass

    upload_progress.pop(uid, None)
    return link


async def upload_video(message, msg, new_file, caption, c_time, *, thumb, duration, width, height, uid):
    resp = await message.reply_video(
        new_file,
        supports_streaming=True,
        parse_mode=None,
        caption=caption,
        thumb=thumb,
        duration=duration,
        width=width,
        height=height,
        progress=_upload_progress_cb(uid),
        progress_args=("Uploading ...", msg, c_time),
    )
    if resp:
        return resp.link

    return None


async def upload_doc(message, msg, c_time, caption, new_file, *, uid):
    resp = await message.reply_document(
        new_file,
        caption=caption,
        progress=_upload_progress_cb(uid),
        progress_args=("Uploading ...", msg, c_time),
    )

    return resp.link if resp else None
