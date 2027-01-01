import glob
import html
import json
import os
from time import time

from psutil import cpu_percent, disk_usage, net_io_counters, virtual_memory
from pyrogram import filters
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from .. import (
    active_tasks,
    app,
    botStartTime,
    data,
    download_dir,
    download_progress,
    encode_progress,
    encoding,
    upload_progress,
)
from ..utils.display_progress import TimeFormatter, humanbytes
from ..utils.encoding import parse_ffmpeg_progress
from ..utils.helper import check_chat
from ..utils.message_meta import _get_forward_source


def get_readable_time(seconds):
    return TimeFormatter(seconds)


def get_readable_file_size(size):
    return humanbytes(size)


def _get_filename(msg):
    """Extract filename from message or its reply."""
    if msg.video and msg.video.file_name:
        return msg.video.file_name
    if msg.document and msg.document.file_name:
        return msg.document.file_name
    if msg.reply_to_message:
        r = msg.reply_to_message
        if r.video and r.video.file_name:
            return r.video.file_name
        if r.document and r.document.file_name:
            return r.document.file_name
    return None


def _get_source_info(msg):
    """Get original forward source info and link (message-level)."""
    title, link = _get_forward_source(msg)
    if not title:
        return None
    if link:
        return f"{title} ({link})"
    return title


def _phase_progress_from_uid(uid):
    """Per-task phase + progress using the live progress registries."""
    if not uid:
        return None
    # Upload (encode_progress is still populated during upload, so check first)
    if uid in upload_progress:
        pct = min(100, int(upload_progress[uid]))
        bar_len = min(10, pct // 10)
        bar = "█" * bar_len + "░" * (10 - bar_len)
        return "\U0001f4e4 Uploading", f"{bar} {pct}%"
    if uid in encode_progress:
        info = encode_progress[uid]
        return (
            "\u23f3 Encoding",
            (
                f"{info.get('pct', 0)}% | FPS:{info.get('fps', 0)} Speed:{info.get('speed', 0)}x "
                f"Threads:{info.get('threads', '?')} Frame:{info.get('frame', 0)}"
            ),
        )
    if uid in download_progress:
        info = download_progress[uid]
        total = info.get("total") or 1
        pct = min(100, int(info.get("current", 0) * 100 / total))
        bar_len = pct // 10
        bar = "█" * bar_len + "░" * (10 - bar_len)
        size_str = f"{get_readable_file_size(info.get('current', 0))} / {get_readable_file_size(total)}"
        return (
            "\U0001f4e5 Downloading",
            f"{bar} {pct}% | {size_str} | Speed: {info.get('speed', 'N/A')}",
        )
    return "⏳ Queued", "Waiting..."


def _get_phase_and_progress(uid=None):
    """Determine current phase (downloading/encoding/uploading) and progress."""
    # Per-task lookup (used when /status iterates active_tasks)
    per_task = _phase_progress_from_uid(uid)
    if per_task is not None:
        return per_task

    # Check download progress first (most recent task)
    if download_progress:
        try:
            _, info = list(download_progress.items())[-1]
            total = info["total"] or 1
            pct = min(100, int(info["current"] * 100 / total))
            bar_len = pct // 10
            bar = "█" * bar_len + "░" * (10 - bar_len)
            size_str = f"{get_readable_file_size(info['current'])} / {get_readable_file_size(total)}"
            return (
                "\U0001f4e5 Downloading",
                f"{bar} {pct}% | {size_str} | Speed: {info.get('speed', 'N/A')}",
            )
        except Exception:
            pass

    # Check if ffmpeg is encoding (most recently updated task's progress file)
    procs = sorted(glob.glob(os.path.join(download_dir, "process_*.txt")), key=os.path.getmtime)
    if procs:
        progress_path = procs[-1]
        uid = os.path.basename(progress_path)[len("process_") : -len(".txt")]
        try:
            with open(progress_path) as f:
                text = f.read()
            frame_val, fps_val, speed_val, time_us, _ = parse_ffmpeg_progress(text)

            # Calculate percentage from time
            pct = None
            if time_us > 0:
                # Try to get total duration from status_{uid}.json
                status_path = os.path.join(download_dir, f"status_{uid}.json")
                if os.path.isfile(status_path):
                    with open(status_path) as sf:
                        status = json.load(sf)
                    if "duration" in status:
                        total_us = status["duration"] * 1_000_000
                        if total_us > 0:
                            pct = min(100, int(time_us * 100 / total_us))

            progress_parts = []
            if pct is not None:
                bar_len = min(10, pct // 10)
                bar = "█" * bar_len + "░" * (10 - bar_len)
                progress_parts.append(f"{bar} {pct}%")
            # Add thread count from encode_progress if available
            threads = ""
            if encode_progress:
                try:
                    _, einfo = list(encode_progress.items())[-1]
                    threads = f" Threads:{einfo.get('threads', '?')}"
                except Exception:
                    pass
            progress_parts.append(f"FPS:{fps_val} Speed:{speed_val}x{threads} Frame:{frame_val}")

            return "\u23f3 Encoding", " | ".join(progress_parts)
        except Exception:
            return "\u23f3 Encoding", "Starting..."

    # Check encode_progress dict (populated by encoding.py handle_progress)
    if encode_progress:
        try:
            _, info = list(encode_progress.items())[-1]
            threads = info.get("threads", "?")
            return (
                "\u23f3 Encoding",
                f"{info['pct']}% | FPS:{info['fps']} Speed:{info['speed']}x Threads:{threads} Frame:{info['frame']}",
            )
        except Exception:
            pass
    # Fallback: if encoding flag is set but process.txt/encode_progress not ready yet
    if encoding:
        return "\u23f3 Encoding", "Starting..."

    return "\U0001f4e5 Downloading", "In progress..."


def _get_task_info(task_msg, uid=None):
    """Build the per-task status line.

    ``uid`` refers to a live task in ``active_tasks`` (registered at download
    start, kept across encode/upload). Without it, falls back to parsing the
    queue message itself.
    """
    meta = active_tasks.get(uid) if uid else None
    if meta:
        user = html.escape(meta["user_name"])
        user_id = meta["user_id"]
        task_type = meta["task_type"]
        filename = html.escape(meta["name"])
    else:
        user = task_msg.from_user.first_name if task_msg.from_user else "Unknown"
        user_id = task_msg.from_user.id if task_msg.from_user else 0

        task_type = "Unknown Task"
        filename = "Unknown File"

        text_content = task_msg.text or task_msg.caption
        if text_content:
            parts = text_content.split(None, 1)
            cmd = parts[0].lower()
            if "/dl" in cmd:
                task_type = "Telegram Download"
            elif "/af" in cmd:
                task_type = "Audio Processing"
            elif "/ddl" in cmd:
                task_type = "Direct Download"
            elif "/batch" in cmd:
                task_type = "Batch Process"

        fname = _get_filename(task_msg)
        if fname:
            filename = html.escape(fname)
            if task_type == "Unknown Task":
                task_type = "Telegram Download"
        elif text_content and ("/ddl" in text_content or "/batch" in text_content):
            filename = "URL Task"

    phase, progress = _get_phase_and_progress(uid)
    source = meta.get("source") if meta else _get_source_info(task_msg)
    source_str = f"\n   \u2514 Source: {html.escape(source)}" if source else ""

    return f"{phase} {task_type}: {filename}\n   \u2514 Progress: {progress}\n   \u2514 User: <a href='tg://user?id={user_id}'>{html.escape(user)}</a>{source_str}"


def _build_status_msg():
    cpu = cpu_percent()
    mem = virtual_memory().percent
    disk = disk_usage(download_dir).free
    upload_speed = humanbytes(net_io_counters().bytes_sent)
    download_speed = humanbytes(net_io_counters().bytes_recv)
    uptime = get_readable_time(time() - botStartTime)

    msg = (
        f"<b>System Status</b>\n"
        f"<b>CPU:</b> {cpu}% | <b>RAM:</b> {mem}%\n"
        f"<b>FREE:</b> {get_readable_file_size(disk)}\n"
        f"<b>UP:</b> {upload_speed} | <b>DL:</b> {download_speed}\n"
        f"<b>Uptime:</b> {uptime}\n\n"
    )

    # Aggregate queue entries (queued/downloading) with live tasks
    # (encoding/uploading — removed from `data` once the download finishes).
    items = []  # (uid, task_msg)
    seen = set()
    for task_msg in data:
        uid = f"{task_msg.chat.id}_{task_msg.id}"
        if uid in seen:
            continue
        seen.add(uid)
        items.append((uid, task_msg))
    for uid in active_tasks:
        if uid in seen:
            continue
        seen.add(uid)
        items.append((uid, None))

    if items:
        msg += f"<b>Active Tasks:</b> {len(items)}\n"
        for i, (uid, task_msg) in enumerate(items):
            info = _get_task_info(task_msg, uid)
            msg += f"{i + 1}. {info}\n"
    else:
        msg += "No Active Tasks!\n"

    return msg


@app.on_message(filters.command("status"))
async def mirror_status(client, message: Message):
    c = await check_chat(message)
    if not c:
        return

    msg = _build_status_msg()
    buttons = InlineKeyboardMarkup([[InlineKeyboardButton("Refresh", callback_data="status ref")]])
    await message.reply(msg, reply_markup=buttons)


@app.on_callback_query(filters.regex("^status"))
async def status_pages(client, query: CallbackQuery):
    from .. import allow_others, owner

    if query.from_user.id not in owner and not allow_others:
        await query.answer("Not authorized", show_alert=True)
        return
    data_split = query.data.split()
    cmd = data_split[1]

    if cmd == "ref":
        msg = _build_status_msg()
        buttons = InlineKeyboardMarkup([[InlineKeyboardButton("Refresh", callback_data="status ref")]])
        try:
            await query.message.edit(text=msg, reply_markup=buttons)
            await query.answer("Refreshed!")
        except Exception as e:
            await query.answer(f"Error: {e}")
    else:
        await query.answer("Unknown command")
