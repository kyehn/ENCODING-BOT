"""Shared message-metadata helpers (forward source, caption, video name).

Single source of truth for the pieces that used to be copy-pasted across
``uploads/telegram.py``, ``existing_quality.py`` and ``status.py``.
"""

import re


def _channel_message_link(chat, mid):
    """Build t.me link for a chat + message id (handles private chats)."""
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{mid}"
    cid = str(chat.id)
    if cid.startswith("-100"):
        cid = cid[4:]
    elif cid.startswith("-"):
        cid = cid[1:]
    return f"https://t.me/c/{cid}/{mid}"


def _message_link(message):
    if not message or not getattr(message, "id", None):
        return None
    chat = message.chat
    return _channel_message_link(chat, message.id)


def _get_forward_source(message):
    """Get original forward source info and link (always message-level).

    Returns ``(name_or_title, link)`` where link may be None.
    """
    for m in [message, message.reply_to_message] if message.reply_to_message else [message]:
        if not m:
            continue
        # Pyrogram v2+ MessageOrigin; deprecated forward_from_* properties
        # are never touched (they emit deprecation warnings).
        fo = m.forward_origin
        if fo:
            kind = getattr(fo, "type", None)
            # MessageOriginType enum -> "CHANNEL"; plain string mock -> itself
            kind = getattr(kind, "name", kind)
            if kind == "CHANNEL":
                # MessageOriginChannel.chat is already a Chat object
                # (types.Chat._parse_channel_chat result)
                chat = fo.chat
                title = chat.title or "channel"
                mid = fo.message_id
                if isinstance(mid, int) and mid > 0:
                    return title, _channel_message_link(chat, mid)
                if chat.username:
                    return title, f"https://t.me/{chat.username}"
                return title, None
            if kind == "CHAT":
                chat = fo.sender_chat
                if chat.username:
                    return chat.title or "chat", f"https://t.me/{chat.username}"
                return chat.title or "chat", None
            if kind == "USER":
                user = fo.sender_user
                return user.first_name or "user", f"tg://user?id={user.id}"
            if kind == "HIDDEN_USER":
                return fo.sender_user_name or "user", None
            if kind == "IMPORT":
                return fo.sender_user_name or "user", None
    # Not forwarded - use the current message link
    if message:
        link = message.link or _message_link(message)
        if link:
            return message.chat.title or "source", link
    return None, None


def _get_original_caption(message):
    """Get the original caption/comment from the message or its reply."""
    for m in [message, message.reply_to_message] if message.reply_to_message else [message]:
        if not m:
            continue
        if m.caption:
            return m.caption
    return None


def _get_video_name_no_ext(message):
    """Get video name without file extension."""
    fname = None
    for m in [message, message.reply_to_message] if message.reply_to_message else [message]:
        if not m:
            continue
        if m.video and m.video.file_name:
            fname = m.video.file_name
            break
        if m.document and m.document.file_name:
            fname = m.document.file_name
            break
    if not fname:
        return None
    return re.sub(r"\.[^.]+$", "", fname)
