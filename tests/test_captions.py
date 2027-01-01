"""Tests for caption building logic (telegram.py)."""

import os

# ---------------------------------------------------------------------------
# Helpers - import the functions under test directly by path manipulation
# so we don't need the full pyrogram / motor stack.
# ---------------------------------------------------------------------------
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _make_message(**overrides):
    """Build a minimal MagicMock that quacks like a pyrogram Message."""
    msg = MagicMock()
    msg.text = overrides.get("text")
    msg.caption = overrides.get("caption")
    msg.link = overrides.get("link", "https://t.me/test/123")

    # video
    video = MagicMock()
    video.file_name = overrides.get("video_file_name")
    msg.video = video if overrides.get("has_video", True) else None

    # document
    doc = MagicMock()
    doc.file_name = overrides.get("doc_file_name")
    msg.document = doc if overrides.get("has_doc", False) else None

    # forward origin (Pyrogram v2+ MessageOrigin)
    fo = MagicMock()
    fo.type = None
    fwd_chat = overrides.get("forward_from_chat")
    fwd_user = overrides.get("forward_from")
    fwd_name = overrides.get("forward_sender_name")
    if fwd_chat is not None:
        fo.type = "CHANNEL"
        fo.chat = fwd_chat
        fo.message_id = overrides.get("forward_from_message_id")
    elif fwd_user is not None:
        fo.type = "USER"
        fo.sender_user = fwd_user
    elif fwd_name is not None:
        fo.type = "HIDDEN_USER"
        fo.sender_user_name = fwd_name
    msg.forward_origin = fo

    # reply
    msg.reply_to_message = overrides.get("reply_to_message")

    return msg


# ---------------------------------------------------------------------------
# _get_forward_source
# ---------------------------------------------------------------------------
class TestGetForwardSource:
    """Test _get_forward_source from existing_quality.py / telegram.py."""

    def _call(self, message):
        """Import the function from existing_quality which is self-contained."""
        from VideoEncoder.utils.existing_quality import _get_forward_source

        return _get_forward_source(message)

    def test_forward_from_chat_with_username(self):
        chat = MagicMock()
        chat.title = "My Channel"
        chat.username = "mychannel"
        msg = _make_message(forward_from_chat=chat)
        title, link = self._call(msg)
        assert title == "My Channel"
        assert link == "https://t.me/mychannel"

    def test_forward_from_chat_with_message_id(self):
        """Link must include message ID for direct message link."""
        chat = MagicMock()
        chat.title = "My Channel"
        chat.username = "mychannel"
        msg = _make_message(forward_from_chat=chat, forward_from_message_id=1804)
        title, link = self._call(msg)
        assert title == "My Channel"
        assert link == "https://t.me/mychannel/1804"

    def test_forward_from_chat_without_username(self):
        chat = MagicMock()
        chat.title = "Private Group"
        chat.username = None
        msg = _make_message(forward_from_chat=chat)
        title, link = self._call(msg)
        assert title == "Private Group"
        assert link is None

    def test_forward_from_user(self):
        user = MagicMock()
        user.first_name = "Alice"
        user.id = 12345
        msg = _make_message(forward_from=user)
        title, link = self._call(msg)
        assert title == "Alice"
        assert link == "tg://user?id=12345"

    def test_forward_sender_name(self):
        msg = _make_message(forward_sender_name="Hidden User")
        title, link = self._call(msg)
        assert title == "Hidden User"
        assert link is None

    def test_no_forward_info(self):
        msg = _make_message()
        msg.link = None
        msg.id = None
        msg.chat = MagicMock()
        msg.chat.title = None
        msg.chat.username = None
        msg.chat.id = 12345
        title, link = self._call(msg)
        assert title is None
        assert link is None

    def test_no_forward_info_fallback_to_message_link(self):
        """When no forward info, fallback to message.link."""
        msg = _make_message()
        msg.link = "https://t.me/c/12345/999"
        title, link = self._call(msg)
        assert link == "https://t.me/c/12345/999"

    def test_checks_reply_to_message(self):
        chat = MagicMock()
        chat.title = "Channel"
        chat.username = "ch1"
        reply = _make_message(forward_from_chat=chat, has_video=False)
        msg = _make_message(reply_to_message=reply)
        title, link = self._call(msg)
        assert title == "Channel"
        assert "ch1" in link

    def test_no_reply_message(self):
        msg = _make_message(reply_to_message=None)
        msg.link = None
        msg.id = None
        msg.chat = MagicMock()
        msg.chat.title = None
        msg.chat.username = None
        msg.chat.id = 12345
        title, link = self._call(msg)
        assert title is None


# ---------------------------------------------------------------------------
# _get_original_caption
# ---------------------------------------------------------------------------
class TestGetOriginalCaption:
    def _call(self, message):
        from VideoEncoder.utils.existing_quality import _get_original_caption

        return _get_original_caption(message)

    def test_direct_caption(self):
        msg = _make_message(caption="Original comment here")
        assert self._call(msg) == "Original comment here"

    def test_reply_caption(self):
        reply = _make_message(caption="Reply caption", has_video=False)
        msg = _make_message(caption=None, reply_to_message=reply)
        assert self._call(msg) == "Reply caption"

    def test_no_caption(self):
        msg = _make_message(caption=None)
        assert self._call(msg) is None

    def test_direct_caption_takes_priority(self):
        reply = _make_message(caption="Reply", has_video=False)
        msg = _make_message(caption="Direct", reply_to_message=reply)
        assert self._call(msg) == "Direct"


# ---------------------------------------------------------------------------
# _get_video_name_no_ext
# ---------------------------------------------------------------------------
class TestGetVideoNameNoExt:
    def _call(self, message):
        from VideoEncoder.utils.existing_quality import _get_video_name_no_ext

        return _get_video_name_no_ext(message)

    def test_simple_mp4(self):
        msg = _make_message(video_file_name="test.mp4")
        assert self._call(msg) == "test"

    def test_complex_chinese_name(self):
        msg = _make_message(video_file_name="寄明月-舞小喵.mp4")
        assert self._call(msg) == "寄明月-舞小喵"

    def test_multiple_dots(self):
        msg = _make_message(video_file_name="my.video.file.mkv")
        assert self._call(msg) == "my.video.file"

    def test_no_extension(self):
        msg = _make_message(video_file_name="noext")
        assert self._call(msg) == "noext"

    def test_no_filename(self):
        msg = _make_message(video_file_name=None)
        assert self._call(msg) is None

    def test_from_reply(self):
        reply = _make_message(video_file_name="reply.mp4", has_video=True)
        msg = _make_message(video_file_name=None, reply_to_message=reply)
        assert self._call(msg) == "reply"

    def test_document_file_name(self):
        msg = _make_message(has_video=False, has_doc=True, doc_file_name="doc.avi")
        assert self._call(msg) == "doc"


# ---------------------------------------------------------------------------
# _build_caption (from telegram.py)
# ---------------------------------------------------------------------------
class TestBuildCaption:
    def _call(self, message):
        from VideoEncoder.utils.uploads.telegram import _build_caption

        return _build_caption(message)

    def test_no_info_returns_none(self):
        msg = _make_message(caption=None, video_file_name=None)
        assert self._call(msg) is None

    def test_preserves_original_caption(self):
        msg = _make_message(caption="My comment", video_file_name="test.mp4")
        result = self._call(msg)
        assert "My comment" in result

    def test_video_name_present(self):
        msg = _make_message(video_file_name="test.mp4")
        result = self._call(msg)
        assert "test" in result
        assert "📹" in result

    def test_video_name_no_extension(self):
        msg = _make_message(video_file_name="test.mp4")
        result = self._call(msg)
        assert ".mp4" not in result

    def test_forward_from_chat_in_caption(self):
        chat = MagicMock()
        chat.title = "Channel"
        chat.username = "mych"
        msg = _make_message(video_file_name="v.mp4", forward_from_chat=chat)
        result = self._call(msg)
        assert "mych" in result
        assert "t.me/mych" in result

    def test_forward_from_chat_with_message_link(self):
        """Caption should use message-level link, not just channel."""
        chat = MagicMock()
        chat.title = "Channel"
        chat.username = "mych"
        msg = _make_message(video_file_name="v.mp4", forward_from_chat=chat, forward_from_message_id=1804)
        result = self._call(msg)
        assert "t.me/mych/1804" in result
        assert "t.me/mych " not in result  # not just channel URL

    def test_forward_from_user_in_caption(self):
        user = MagicMock()
        user.first_name = "Bob"
        user.id = 999
        msg = _make_message(video_file_name="v.mp4", forward_from=user)
        result = self._call(msg)
        assert "999" in result

    def test_complex_chinese_name_in_caption(self):
        msg = _make_message(video_file_name="寄明月-舞小喵.mp4")
        result = self._call(msg)
        assert "寄明月-舞小喵" in result

    def test_single_newline_separator(self):
        """Caption should use single newline, not double."""
        msg = _make_message(caption="Comment", video_file_name="v.mp4")
        result = self._call(msg)
        assert "\n\n" not in result

    def test_forward_source_not_duplicated(self):
        """If video name link already uses the forward source, don't duplicate."""
        chat = MagicMock()
        chat.title = "Channel"
        chat.username = "mych"
        msg = _make_message(video_file_name="v.mp4", forward_from_chat=chat)
        result = self._call(msg)
        assert result.count("mych") == 1
