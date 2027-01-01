"""Callback query dispatcher.

The old implementation was one ~380-line if/elif chain with a dozen
copy-pasted toggle/cycle handlers. Settings toggles and cycles are now
table-driven (`_TOGGLES` / `_CYCLES`); only genuinely unique flows keep a
dedicated handler (bits/HEVC interplay, CRF arithmetic, cancel, quality
pick, audio selector).
"""

from pyrogram import Client
from pyrogram.types import CallbackQuery

from .. import LOGGER, app, data, pending_quality_videos
from ..plugins.queue import queue_answer
from ..utils.database.access_db import db
from ..utils.existing_quality import send_existing_quality
from ..utils.settings import AudioSettings, ExtraSettings, OpenSettings, VideoSettings
from ..utils.tasks import _spawn, _start_next_download, cancel_all_tasks
from ..video_utils.audio_selector import sessions
from .start import showw_status

_NAV = {
    "VideoSettings": "video",
    "OpenSettings": "open",
    "AudioSettings": "audio",
    "ExtraSettings": "extra",
}

_REFRESH = {
    "video": VideoSettings,
    "open": OpenSettings,
    "audio": AudioSettings,
    "extra": ExtraSettings,
}


async def _toggle(cb, *, getter, setter, kw, refresh, alert_on_enable=None):
    """Flip a boolean setting and redraw the settings panel."""
    user_id = cb.from_user.id
    current = await getattr(db, getter)(user_id)
    new_value = not current
    await getattr(db, setter)(user_id, **{kw: new_value})
    if new_value and alert_on_enable:
        await cb.answer(alert_on_enable, show_alert=True)
    await refresh(cb.message, user_id=user_id)


async def _cycle(cb, *, getter, setter, kw, values, refresh, alert_map=None):
    """Advance a cyclic setting to its next value and redraw the panel."""
    user_id = cb.from_user.id
    current = await getattr(db, getter)(user_id)
    try:
        nxt = values[(values.index(current) + 1) % len(values)]
    except ValueError:
        nxt = values[0]
    await getattr(db, setter)(user_id, **{kw: nxt})
    alert = (alert_map or {}).get(current)
    if alert:
        await cb.answer(alert, show_alert=True)
    await refresh(cb.message, user_id=user_id)


# data -> (getter, setter, kw, refresh panel, alert when turning ON)
_TOGGLES = {
    "triggerUploadMode": ("get_upload_as_doc", "set_upload_as_doc", "upload_as_doc", "extra"),
    "triggerResize": ("get_resize", "set_resize", "resize", "extra"),
    "triggerMetadata": ("get_metadata_w", "set_metadata_w", "metadata", "extra"),
    "triggerVideo": ("get_watermark", "set_watermark", "watermark", "extra"),
    "triggerMotion": ("get_motion_watermark", "set_motion_watermark", "motion", "extra"),
    "triggerHardsub": ("get_hardsub", "set_hardsub", "hardsub", "extra"),
    "triggerSubtitles": ("get_subtitles", "set_subtitles", "subtitles", "extra"),
    "triggerHevc": ("get_hevc", "set_hevc", "hevc", "video", "H265 need more time for encoding video"),
    "triggercabac": ("get_cabac", "set_cabac", "cabac", "video"),
    "triggeraspect": ("get_aspect", "set_aspect", "aspect", "video", "This will help to force video to 16:9"),
}

# data -> (getter, setter, kw, values, refresh panel, alert when leaving value)
_CYCLES = {
    "triggerOpacity": ("get_motion_opacity", "set_motion_opacity", "opacity", ["50", "75", "100"], "extra"),
    "triggerextensions": ("get_extensions", "set_extensions", "extensions", ["MP4", "MKV", "AVI"], "video"),
    "triggerframe": (
        "get_frame",
        "set_frame",
        "frame",
        ["ntsc", "source", "pal", "film", "23.976", "30", "60"],
        "video",
    ),
    "triggerPreset": (
        "get_preset",
        "set_preset",
        "preset",
        ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
        "video",
    ),
    "triggersamplerate": ("get_samplerate", "set_samplerate", "sample", ["44.1K", "48K", "source"], "audio"),
    "triggerbitrate": (
        "get_bitrate",
        "set_bitrate",
        "bitrate",
        ["400", "320", "256", "224", "192", "160", "128", "96", "64", "48", "source"],
        "audio",
    ),
    "triggerAudioCodec": ("get_audio", "set_audio", "audio", ["dd", "copy", "aac", "opus", "alac", "vorbis"], "audio"),
    "triggerAudioChannels": (
        "get_channels",
        "set_channels",
        "channels",
        ["source", "1.0", "2.0", "2.1", "5.1", "7.1"],
        "audio",
        {"5.1": "7.1 is for bluray only."},
    ),
    "triggerResolution": (
        "get_resolution",
        "set_resolution",
        "resolution",
        ["OG", "1080", "720", "480", "576"],
        "video",
    ),
    "triggertune": (
        "get_tune",
        "set_tune",
        "tune",
        ["film", "animation", "grain", "fastdecode", "zerolatency", "none"],
        "video",
    ),
    "triggerreframe": (
        "get_reframe",
        "set_reframe",
        "reframe",
        ["pass", "4", "8", "16"],
        "video",
        {"8": "Reframe 16 maybe not support"},
    ),
}


async def _bits_handler(bot: Client, cb: CallbackQuery):
    """10-bit is only meaningful with HEVC; keep H.264 forced to 8-bit."""
    user_id = cb.from_user.id
    current = await db.get_bits(user_id)
    if await db.get_hevc(user_id):
        await db.set_bits(user_id, bits=not current)
    elif current:
        await db.set_bits(user_id, bits=False)
    else:
        await cb.answer("H264 don't support 10 bits in this bot.", show_alert=True)
    await VideoSettings(cb.message, user_id=user_id)


async def _crf_handler(bot: Client, cb: CallbackQuery):
    user_id = cb.from_user.id
    next_crf = int(await db.get_crf(user_id)) + 1
    await db.set_crf(user_id, crf=18 if next_crf > 30 else next_crf)
    await VideoSettings(cb.message, user_id=user_id)


async def _close_handler(bot: Client, cb: CallbackQuery):
    await cb.message.delete(True)


async def _watermark_note(bot: Client, cb: CallbackQuery):
    await cb.answer("Sir, this button not works XD\n\nPress Bottom Buttons.", show_alert=True)


async def _cancel_handler(bot: Client, cb: CallbackQuery):
    # Owner cancels everything; anyone else only when ALLOW_OTHERS (the
    # button itself is only shown on the owner's own encode anyway).
    if not data:
        await cb.answer("Nothing to cancel or process already finished!", show_alert=True)
        return
    cancel_all_tasks()
    try:
        await cb.message.edit_text("🚦🚦 Process Cancelled 🚦🚦")
    except Exception:
        pass


async def _stats_handler(bot: Client, cb: CallbackQuery):
    stats = await showw_status(bot)
    stats = stats.replace("<b>", "").replace("</b>", "")
    await cb.answer(stats, show_alert=True)


async def _quality_pick(bot: Client, cb: CallbackQuery):
    parts = cb.data.split("#")
    if len(parts) < 3:
        await cb.answer("Invalid request.", show_alert=True)
        return
    msg_uid = parts[1]
    idx = int(parts[2])
    info = pending_quality_videos.get(msg_uid)
    if not info:
        await cb.answer("This request has expired. Please use /dl again.", show_alert=True)
        return
    if cb.from_user.id != info["user_id"]:
        await cb.answer("This isn't your request!", show_alert=True)
        return
    try:
        original = await bot.get_messages(info["chat_id"], info["target_message_id"])
    except Exception:
        await cb.answer("Could not fetch the original video.", show_alert=True)
        return
    if not original or not original.video or not original.alternative_videos:
        await cb.answer("The video is no longer available.", show_alert=True)
        return
    if idx >= len(original.alternative_videos):
        await cb.answer("Invalid quality selection.", show_alert=True)
        return
    alt = original.alternative_videos[idx]
    await send_existing_quality(bot, cb.message, alt, original_message=original)
    del pending_quality_videos[msg_uid]


async def _quality_requeue(bot: Client, cb: CallbackQuery):
    parts = cb.data.split("#")
    if len(parts) < 2:
        await cb.answer("Invalid request.", show_alert=True)
        return
    msg_uid = parts[1]
    info = pending_quality_videos.get(msg_uid)
    if not info:
        await cb.answer("This request has expired. Please use /dl again.", show_alert=True)
        return
    if cb.from_user.id != info["user_id"]:
        await cb.answer("This isn't your request!", show_alert=True)
        return
    try:
        cmd_msg = await bot.get_messages(info["cmd_chat_id"], info["cmd_message_id"])
    except Exception:
        await cb.answer("Could not fetch the original command.", show_alert=True)
        return
    await cb.message.delete()
    data.append(cmd_msg)
    if len(data) == 1:
        _spawn(_start_next_download())
    else:
        await cmd_msg.reply("📔 Waiting for queue...")
    del pending_quality_videos[msg_uid]


async def _audio_selector_cb(bot: Client, cb: CallbackQuery):
    user_id = cb.from_user.id
    if user_id in sessions:
        await sessions[user_id].resolve_callback(cb)
    else:
        await cb.answer("Session expired. Please try again.", show_alert=True)


async def _queue_page(bot: Client, cb: CallbackQuery):
    await queue_answer(app, cb)


@app.on_callback_query()
async def callback_handlers(bot: Client, cb: CallbackQuery):
    try:
        data_ = cb.data

        # Dynamic / prefixed callbacks
        if data_.startswith("eq#"):  # existing-quality pick
            await _quality_pick(bot, cb)
        elif data_.startswith("eq_enc#"):  # existing-quality re-queue
            await _quality_requeue(bot, cb)
        elif "audiosel" in data_:
            await _audio_selector_cb(bot, cb)
        elif data_.startswith("queue+"):
            await _queue_page(bot, cb)
        # Exact-match handlers
        elif data_ == "cancel":
            await _cancel_handler(bot, cb)
        elif data_ == "stats":
            await _stats_handler(bot, cb)
        elif data_ == "triggerBits":
            await _bits_handler(bot, cb)
        elif data_ == "triggerCRF":
            await _crf_handler(bot, cb)
        elif data_ == "Watermark":
            await _watermark_note(bot, cb)
        elif data_ in _NAV:
            await _REFRESH[_NAV[data_]](cb.message, user_id=cb.from_user.id)
        elif data_ in _TOGGLES:
            getter, setter, kw, refresh, *alert = _TOGGLES[data_]
            await _toggle(
                cb,
                getter=getter,
                setter=setter,
                kw=kw,
                refresh=_REFRESH[refresh],
                alert_on_enable=alert[0] if alert else None,
            )
        elif data_ in _CYCLES:
            getter, setter, kw, values, refresh, *alert_map = _CYCLES[data_]
            await _cycle(
                cb,
                getter=getter,
                setter=setter,
                kw=kw,
                values=values,
                refresh=_REFRESH[refresh],
                alert_map=alert_map[0] if alert_map else None,
            )
        elif data_ == "closeMeh":
            await _close_handler(bot, cb)
        else:
            LOGGER.warning(f"Unhandled callback data: {data_!r}")
    except Exception as e:
        LOGGER.error(f"Error in callback_handlers: {e}")
        try:
            await cb.answer("An error occurred. Please try again later.", show_alert=True)
        except Exception:
            pass
