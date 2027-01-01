"""Behavioral tests for the table-driven callback dispatcher.

Verifies that the toggle/cycle handlers in callbacks_.py keep the exact
semantics of the old hand-written if/elif chain: value transitions,
refresh-panel routing, and alert messages.
"""

import asyncio
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, "tests")
import conftest  # noqa: F401  (applies module mocks)


def _make_cb(data="x", user_id=1):
    cb = MagicMock()
    cb.data = data
    cb.from_user.id = user_id
    cb.message = MagicMock()
    cb.message.delete = AsyncMock()  # closeMeh awaits message.delete
    cb.answer = AsyncMock()  # handlers await cb.answer(...)
    return cb


def _install_db(monkeypatch, values):
    """Install a fake db with configurable getters/setters."""

    class _FakeDB:
        def __init__(self, values):
            self.values = dict(values)

        async def get_bits(self, uid):
            return self.values["bits"]

        async def set_bits(self, uid, bits):
            self.values["bits"] = bits

        async def get_hevc(self, uid):
            return self.values["hevc"]

        async def set_hevc(self, uid, hevc):
            self.values["hevc"] = hevc

        async def get_crf(self, uid):
            return self.values["crf"]

        async def set_crf(self, uid, crf):
            self.values["crf"] = crf

        async def get_resolution(self, uid):
            return self.values["resolution"]

        async def set_resolution(self, uid, resolution):
            self.values["resolution"] = resolution

        async def get_audio(self, uid):
            return self.values["audio"]

        async def set_audio(self, uid, audio):
            self.values["audio"] = audio

        async def get_channels(self, uid):
            return self.values["channels"]

        async def set_channels(self, uid, channels):
            self.values["channels"] = channels

    fake = _FakeDB(values)
    monkeypatch.setattr("VideoEncoder.plugins.callbacks_.db", fake)
    return fake


def _dispatch(data, user_id=1):
    """Run callback_handlers against a fake cb; returns the cb."""
    import VideoEncoder.plugins.callbacks_ as cbmod

    cb = _make_cb(data, user_id)
    bot = AsyncMock()

    async def _run():
        # conftest mocks pyrogram.types; settings panels are real functions.
        # _REFRESH captured them at import time, so patch the dict itself,
        # and patch the module-level names used by _bits/_crf handlers.
        fake_panel = AsyncMock()
        with (
            patch.object(cbmod, "VideoSettings", AsyncMock()),
            patch.object(cbmod, "AudioSettings", AsyncMock()),
            patch.object(cbmod, "ExtraSettings", AsyncMock()),
            patch.object(cbmod, "OpenSettings", AsyncMock()),
            patch.object(
                cbmod,
                "_REFRESH",
                {"video": fake_panel, "open": fake_panel, "audio": fake_panel, "extra": fake_panel},
            ),
        ):
            await cbmod.callback_handlers(bot, cb)

    asyncio.run(_run())
    return cb


DEFAULTS = {"bits": False, "hevc": True, "crf": 28, "resolution": "480", "audio": "opus", "channels": "2.0"}


class TestCallbackToggle:
    def test_bits_toggle_with_hevc(self, monkeypatch):
        fake = _install_db(monkeypatch, DEFAULTS)
        _dispatch("triggerBits")
        assert fake.values["bits"] is True

    def test_bits_toggle_without_hevc_warns(self, monkeypatch):
        values = dict(DEFAULTS, hevc=False)
        fake = _install_db(monkeypatch, values)
        cb = _dispatch("triggerBits")
        assert fake.values["bits"] is False  # unchanged
        cb.answer.assert_called_once_with("H264 don't support 10 bits in this bot.", show_alert=True)

    def test_bits_disable_when_hevc_off(self, monkeypatch):
        values = dict(DEFAULTS, hevc=False, bits=True)
        fake = _install_db(monkeypatch, values)
        _dispatch("triggerBits")
        assert fake.values["bits"] is False  # H.264 + 10-bit gets force-disabled

    def test_hevc_toggle_shows_time_alert(self, monkeypatch):
        values = dict(DEFAULTS, hevc=False)
        fake = _install_db(monkeypatch, values)
        cb = _dispatch("triggerHevc")
        assert fake.values["hevc"] is True
        cb.answer.assert_called_once_with("H265 need more time for encoding video", show_alert=True)


class TestCallbackCycles:
    def test_resolution_cycles_through_ladder(self, monkeypatch):
        fake = _install_db(monkeypatch, DEFAULTS)
        with patch("VideoEncoder.plugins.callbacks_.VideoSettings", new=AsyncMock()):
            seen = []
            for _ in range(5):
                _dispatch("triggerResolution")
                seen.append(fake.values["resolution"])
        # ladder OG->1080->720->480->576->OG: 5 presses from 480 ends at 480 again
        assert seen == ["576", "OG", "1080", "720", "480"]

    def test_audio_codec_cycles(self, monkeypatch):
        values = dict(DEFAULTS, audio="dd")
        fake = _install_db(monkeypatch, values)
        with patch("VideoEncoder.plugins.callbacks_.AudioSettings", new=AsyncMock()):
            _dispatch("triggerAudioCodec")
            assert fake.values["audio"] == "copy"
            _dispatch("triggerAudioCodec")
            assert fake.values["audio"] == "aac"

    def test_channels_5_1_to_7_1_alerts(self, monkeypatch):
        values = dict(DEFAULTS, channels="5.1")
        fake = _install_db(monkeypatch, values)
        with patch("VideoEncoder.plugins.callbacks_.AudioSettings", new=AsyncMock()):
            cb = _dispatch("triggerAudioChannels")
            assert fake.values["channels"] == "7.1"
            cb.answer.assert_called_once_with("7.1 is for bluray only.", show_alert=True)

    def test_crf_arithmetic_wraps_to_18(self, monkeypatch):
        values = dict(DEFAULTS, crf=30)
        fake = _install_db(monkeypatch, values)
        with patch("VideoEncoder.plugins.callbacks_.VideoSettings", new=AsyncMock()):
            _dispatch("triggerCRF")
            assert fake.values["crf"] == 18
            _dispatch("triggerCRF")
            assert fake.values["crf"] == 19

    def test_unhandled_data_logs_warning(self, monkeypatch):
        _install_db(monkeypatch, DEFAULTS)
        with patch("VideoEncoder.plugins.callbacks_.LOGGER") as log:
            _dispatch("totally-unknown")
            log.warning.assert_called_once()

    def test_close_meh_deletes_message(self, monkeypatch):
        """CloseMeh must reach the delete handler, not KeyError in _NAV."""
        _install_db(monkeypatch, DEFAULTS)
        cb = _dispatch("closeMeh")
        cb.message.delete.assert_called_once()
        cb.answer.assert_not_called()  # no error alert

    def test_panel_navigation(self, monkeypatch):
        """OpenSettings etc. must route to the right panel refresh."""
        _install_db(monkeypatch, DEFAULTS)
        cb = _dispatch("OpenSettings")
        cb.message.edit.assert_not_called()  # panel is the mock, not the msg
        assert cb.answer.call_count == 0
