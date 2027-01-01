"""Tests for truncated/corrupted download protection."""

import asyncio
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestIsMediaFileValid:
    """is_media_file_valid must reject anything ffprobe cannot read.

    A truncated download (missing moov atom) fails ffprobe with a non-zero
    exit code but still exists on disk with a plausible size — the exact
    failure mode seen in production (Encoding failed: ... not created or is
    0 bytes after the input was accepted).
    """

    def _call(self, filepath):
        from VideoEncoder.utils.encoding import is_media_file_valid

        return is_media_file_valid(filepath)

    def test_accepts_probeable_file(self, tmp_path, monkeypatch):
        p = tmp_path / "ok.mp4"
        p.write_bytes(b"fake")

        def fake_run(cmd, **kwargs):
            assert cmd[0] == "ffprobe"
            return subprocess.CompletedProcess(cmd, returncode=0)

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        assert self._call(str(p)) is True

    def test_rejects_unreadable_file(self, tmp_path, monkeypatch):
        """Ffprobe exits non-zero (moov atom not found); check=True raises."""
        p = tmp_path / "truncated.mp4"
        p.write_bytes(b"\x00" * 100)  # no moov atom, no real container

        def fake_run(cmd, **kwargs):
            if kwargs.get("check"):
                raise subprocess.CalledProcessError(1, cmd, stderr=b"moov atom not found")
            return subprocess.CompletedProcess(cmd, returncode=1)

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        assert self._call(str(p)) is False

    def test_rejects_missing_file(self, tmp_path, monkeypatch):
        p = tmp_path / "gone.mp4"

        def fake_run(cmd, **kwargs):
            raise FileNotFoundError(cmd[0])

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        assert self._call(str(p)) is False

    def test_rejects_timeout(self, tmp_path, monkeypatch):
        p = tmp_path / "slow.mp4"
        p.write_bytes(b"x")

        def fake_run(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd[0], 30)

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        assert self._call(str(p)) is False

    def test_passes_probe_flags(self, tmp_path, monkeypatch):
        p = tmp_path / "probe.mp4"
        p.write_bytes(b"x")
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, returncode=0)

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        self._call(str(p))
        assert seen["cmd"][0] == "ffprobe"
        assert "-show_entries" in seen["cmd"]
        assert "format=format_name" in seen["cmd"]
        assert seen["kwargs"]["check"] is True
        assert seen["kwargs"]["capture_output"] is True
        assert seen["kwargs"]["timeout"] == 30


async def _noop_edit(*a, **kw):
    """Instantly-awaitable stand-in for message.edit."""


class TestHandleEncodeSkipsCorruptFile:
    """handle_encode must reject a corrupt download before running ffmpeg."""

    def test_corrupt_file_is_rejected_early(self, tmp_path):
        """Corrupt input: no ffmpeg, file deleted, user told, None returned."""
        src = tmp_path / "truncated.mp4"
        src.write_bytes(b"\x00" * 64)
        edits = []

        async def fake_edit(text, *a, **kw):
            edits.append(text)

        async def run():
            from unittest.mock import AsyncMock, MagicMock, patch

            from VideoEncoder.utils import helper

            with (
                patch.object(helper, "is_media_file_valid", return_value=False),
                patch.object(helper, "encode", new=AsyncMock()) as encode_mock,
                patch.object(helper, "extract_subs", new=AsyncMock()),
                patch.object(helper.db, "get_hardsub", new=AsyncMock(return_value=False)),
                patch.object(helper, "upload_worker", new=AsyncMock()),
            ):
                msg = MagicMock()
                msg.edit = fake_edit
                message = MagicMock()
                message.from_user.id = 1
                result = await helper.handle_encode(str(src), message, msg)
                return result, encode_mock

        result, encode_mock = asyncio.new_event_loop().run_until_complete(run())
        from VideoEncoder.utils import helper

        assert result is None
        encode_mock.assert_not_awaited()  # ffmpeg must never start
        assert not src.exists()  # corrupt input cleaned up
        assert edits == [helper.CORRUPT_FILE_MESSAGE]

    def test_remove_failure_does_not_break_skipping(self, tmp_path, monkeypatch):
        """os.remove failing (e.g. already gone) must not crash the reject path."""
        src = tmp_path / "truncated.mp4"
        src.write_bytes(b"\x00" * 64)
        edits = []

        async def fake_edit(text, *a, **kw):
            edits.append(text)

        async def run():
            from unittest.mock import AsyncMock, MagicMock, patch

            from VideoEncoder.utils import helper

            with (
                patch.object(helper, "is_media_file_valid", return_value=False),
                patch.object(helper, "encode", new=AsyncMock()) as encode_mock,
                patch.object(helper, "extract_subs", new=AsyncMock()),
                patch.object(helper.db, "get_hardsub", new=AsyncMock(return_value=False)),
                patch.object(helper.os, "remove", side_effect=OSError("gone")) as remove_mock,
            ):
                msg = MagicMock()
                msg.edit = fake_edit
                message = MagicMock()
                message.from_user.id = 1
                result = await helper.handle_encode(str(src), message, msg)
                return result, encode_mock, remove_mock

        result, encode_mock, remove_mock = asyncio.new_event_loop().run_until_complete(run())
        from VideoEncoder.utils import helper

        assert result is None
        encode_mock.assert_not_awaited()
        remove_mock.assert_called_once()
        assert edits == [helper.CORRUPT_FILE_MESSAGE]

    def test_valid_file_still_encodes(self):
        """Valid input: unchanged behaviour — encode then upload."""

        async def run():
            from unittest.mock import AsyncMock, MagicMock, patch

            from VideoEncoder.utils import helper

            with (
                patch.object(helper, "is_media_file_valid", return_value=True),
                patch.object(helper, "encode", new=AsyncMock(return_value="/tmp/out.mkv")) as encode_mock,
                patch.object(helper, "extract_subs", new=AsyncMock(return_value=None)),
                patch.object(helper.db, "get_hardsub", new=AsyncMock(return_value=False)),
                patch.object(helper, "upload_worker", new=AsyncMock(return_value="https://t.me/x")) as upload_mock,
            ):
                msg = MagicMock()
                msg.edit = _noop_edit
                message = MagicMock()
                message.from_user.id = 1
                result = await helper.handle_encode("/tmp/valid.mp4", message, msg)
                return result, encode_mock, upload_mock

        result, encode_mock, upload_mock = asyncio.new_event_loop().run_until_complete(run())
        assert result == "https://t.me/x"
        encode_mock.assert_awaited_once()
        upload_mock.assert_awaited_once()

    def test_probeable_audio_input_is_not_rejected(self, tmp_path, monkeypatch):
        """A read-only valid audio file (AF mode) must pass the guard.

        is_media_file_valid only checks that a real container is readable —
        it must not reject audio-only inputs, which the AF flow encodes.
        """
        from VideoEncoder.utils.encoding import is_media_file_valid

        p = tmp_path / "track.mp3"
        p.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00")
        encoded = f"{os.fsdecode(p)}"

        def fake_run(cmd, **kwargs):
            # ffprobe reports a readable "mp3" container -> success
            proc = subprocess.CompletedProcess(cmd, returncode=0, stdout=b"mp3\n")
            # simulate real subprocess.run semantics: on check=True failure raise
            if kwargs.get("check") and proc.returncode != 0:
                raise subprocess.CalledProcessError(proc.returncode, cmd)
            return proc

        monkeypatch.setattr("VideoEncoder.utils.encoding.subprocess.run", fake_run)
        assert is_media_file_valid(encoded) is True
