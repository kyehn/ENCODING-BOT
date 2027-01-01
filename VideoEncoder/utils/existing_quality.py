from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ..utils.message_meta import _get_forward_source, _get_original_caption, _get_video_name_no_ext


def build_quality_menu(alt_videos, msg_uid):
    buttons = []
    for i, alt in enumerate(alt_videos):
        size_mb = alt.file_size // (1024 * 1024) if alt.file_size else 0
        label = f"📥 {alt.width}x{alt.height}"
        if size_mb:
            label += f" ({size_mb}MB)"
        if alt.codec:
            label += f" [{alt.codec}]"
        buttons.append([InlineKeyboardButton(label, callback_data=f"eq#{msg_uid}#{i}")])

    buttons.append([InlineKeyboardButton("⚙️ Encode with my Settings", callback_data=f"eq_enc#{msg_uid}")])
    return InlineKeyboardMarkup(buttons)


def build_existing_quality_caption(message):
    """Build caption for existing quality video, same logic as encoded video."""
    parts = []
    orig_caption = _get_original_caption(message)
    if orig_caption:
        parts.append(orig_caption)

    video_name = _get_video_name_no_ext(message)
    if video_name:
        _, source_link = _get_forward_source(message)
        if source_link:
            parts.append(f'📹 <a href="{source_link}">{video_name}</a>')
        else:
            parts.append(f"📹 {video_name}")

    return "\n".join(parts) if parts else None


async def send_existing_quality(bot, cb_message, alt_video, original_message=None):
    await cb_message.edit(f"📤 Sending {alt_video.width}x{alt_video.height}...")

    caption = None
    if original_message:
        caption = build_existing_quality_caption(original_message)
    if not caption:
        caption = alt_video.file_name or f"{alt_video.width}x{alt_video.height}"

    try:
        resp = await bot.send_video(
            cb_message.chat.id,
            alt_video.file_id,
            supports_streaming=True,
            caption=caption,
            parse_mode=None,
        )
    except Exception as e:
        await cb_message.edit(f"❌ Failed: {e}")
        return None

    await cb_message.delete()
    return resp
