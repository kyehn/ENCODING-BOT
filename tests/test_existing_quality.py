"""Tests for existing quality feature."""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestBuildQualityMenu:
    """Test build_quality_menu from existing_quality.py."""

    def _call(self, alt_videos, msg_uid):
        from VideoEncoder.utils.existing_quality import build_quality_menu

        return build_quality_menu(alt_videos, msg_uid)

    def _make_alt_video(self, width=1920, height=1080, file_size=5_000_000, codec="h264"):
        alt = MagicMock()
        alt.width = width
        alt.height = height
        alt.file_size = file_size
        alt.codec = codec
        return alt

    def test_creates_buttons_for_each_quality(self):
        alts = [self._make_alt_video(1920, 1080), self._make_alt_video(1280, 720)]
        keyboard = self._call(alts, "test_uid")
        # 2 quality buttons + 1 encode button = 3 rows
        assert len(keyboard.inline_keyboard) == 3

    def test_button_label_contains_resolution(self):
        alts = [self._make_alt_video(1920, 1080)]
        keyboard = self._call(alts, "test_uid")
        label = keyboard.inline_keyboard[0][0].text
        assert "1920x1080" in label

    def test_button_label_contains_size(self):
        alts = [self._make_alt_video(file_size=5_242_880)]  # ~5MB
        keyboard = self._call(alts, "test_uid")
        label = keyboard.inline_keyboard[0][0].text
        assert "5MB" in label

    def test_button_label_contains_codec(self):
        alts = [self._make_alt_video(codec="h265")]
        keyboard = self._call(alts, "test_uid")
        label = keyboard.inline_keyboard[0][0].text
        assert "h265" in label

    def test_encode_button_exists(self):
        alts = [self._make_alt_video()]
        keyboard = self._call(alts, "test_uid")
        encode_btn = keyboard.inline_keyboard[-1][0]
        assert "Encode" in encode_btn.text

    def test_callback_data_format(self):
        alts = [self._make_alt_video()]
        keyboard = self._call(alts, "uid123")
        btn = keyboard.inline_keyboard[0][0]
        assert btn.callback_data == "eq#uid123#0"

    def test_encode_callback_format(self):
        alts = [self._make_alt_video()]
        keyboard = self._call(alts, "uid123")
        btn = keyboard.inline_keyboard[-1][0]
        assert btn.callback_data == "eq_enc#uid123"


class TestBuildExistingQualityCaption:
    """Test build_existing_quality_caption."""

    def _call(self, message):
        from VideoEncoder.utils.existing_quality import build_existing_quality_caption

        return build_existing_quality_caption(message)

    def _make_message(self, **overrides):
        msg = MagicMock()
        msg.caption = overrides.get("caption")
        msg.video = MagicMock()
        msg.video.file_name = overrides.get("video_file_name", "test.mp4")
        msg.document = None
        msg.reply_to_message = overrides.get("reply_to_message")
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
        return msg

    def test_preserves_original_caption(self):
        msg = self._make_message(caption="Original comment")
        result = self._call(msg)
        assert "Original comment" in result

    def test_video_name_without_extension(self):
        msg = self._make_message(video_file_name="video.mp4")
        result = self._call(msg)
        assert "video" in result
        assert ".mp4" not in result

    def test_forward_source_included(self):
        chat = MagicMock()
        chat.title = "Channel"
        chat.username = "ch1"
        msg = self._make_message(forward_from_chat=chat)
        result = self._call(msg)
        assert "ch1" in result  # Source link is present

    def test_complex_chinese_name(self):
        msg = self._make_message(video_file_name="寄明月-舞小喵.mp4")
        result = self._call(msg)
        assert "寄明月-舞小喵" in result

    def test_no_info_returns_none(self):
        msg = MagicMock()
        msg.caption = None
        msg.video = MagicMock()
        msg.video.file_name = None
        msg.document = None
        msg.reply_to_message = None
        msg.forward_from = None
        msg.forward_origin = MagicMock()
        msg.forward_origin.sender_chat = None
        msg.forward_origin.sender_user = None
        msg.forward_origin.sender_name = None
        msg.forward_sender_name = None
        result = self._call(msg)
        assert result is None


class TestSendExistingQuality:
    """Test send_existing_quality uses file_id directly."""

    def test_uses_send_video_with_file_id(self):
        import inspect

        from VideoEncoder.utils.existing_quality import send_existing_quality

        source = inspect.getsource(send_existing_quality)
        # Must use bot.send_video with alt_video.file_id
        assert "send_video" in source
        assert "alt_video.file_id" in source

    def test_no_download_media(self):
        import inspect

        from VideoEncoder.utils.existing_quality import send_existing_quality

        source = inspect.getsource(send_existing_quality)
        assert "download_media" not in source

    def test_accepts_original_message(self):
        import inspect

        from VideoEncoder.utils.existing_quality import send_existing_quality

        sig = inspect.signature(send_existing_quality)
        assert "original_message" in sig.parameters
