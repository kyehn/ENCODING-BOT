"""Integration tests: simulate the full encode flow with mocked dependencies."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestEncodeFlowIntegration:
    """Test the full encode flow with mocked dependencies."""

    def test_encode_builds_correct_ffmpeg_command(self):
        """Verify the ffmpeg command structure without actually running it."""
        import inspect

        from VideoEncoder.utils.encoding import _assemble_command

        source = inspect.getsource(_assemble_command)

        # Must have progress flag
        assert '"-progress"' in source or "'-progress'" in source or "-progress" in source
        # Must have hide_banner
        assert "hide_banner" in source
        # Must have -y (overwrite)
        assert '"-y"' in source or "'-y'" in source or "-y" in source

    def test_handle_progress_reads_process_txt(self):
        """handle_progress should read from a per-task process file."""
        import inspect

        from VideoEncoder.utils.encoding import handle_progress

        source = inspect.getsource(handle_progress)
        assert 'f"process_{uid}.txt"' in source

    def test_handle_progress_writes_status_json(self):
        """handle_progress should write duration to a per-task status file."""
        import inspect

        from VideoEncoder.utils.encoding import handle_progress

        source = inspect.getsource(handle_progress)
        assert 'f"status_{uid}.json"' in source
        assert '"duration"' in source

    def test_encode_checks_output_not_same_as_input(self):
        """encode() must verify output != input."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        source = inspect.getsource(encode)
        assert "output_filepath == filepath" in source


class TestDownloadFlowIntegration:
    """Test the download flow."""

    def test_handle_tg_down_uses_progress_callback(self):
        """handle_tg_down should use progress_for_pyrogram."""
        import inspect

        from VideoEncoder.utils.tasks import handle_tg_down

        source = inspect.getsource(handle_tg_down)
        assert "progress_for_pyrogram" in source

    def test_handle_tasks_shows_filename(self):
        """handle_tasks should show filename in initial message."""
        import inspect

        from VideoEncoder.utils.tasks import handle_tasks

        source = inspect.getsource(handle_tasks)
        assert "fname" in source or "filename" in source

    def test_tg_task_shows_encoding_emoji(self):
        """tg_task should show ⏳ emoji when encoding."""
        import inspect

        from VideoEncoder.utils.tasks import tg_task

        source = inspect.getsource(tg_task)
        assert "⏳" in source

    def test_handle_tg_down_uses_stall_detection(self):
        """handle_tg_down must use stall-based timeout, not hardcoded wall-clock timeout."""
        import inspect

        from VideoEncoder.utils.tasks import handle_tg_down

        source = inspect.getsource(handle_tg_down)
        # Must track progress bytes
        assert "tracker" in source
        assert "last_bytes" in source
        assert "last_time" in source
        # Must monitor via asyncio.wait (not asyncio.wait_for)
        assert "asyncio.wait(" in source
        # Must retry on stall
        assert "download_retries" in source
        assert "max_attempts" in source
        assert "Retrying download" in source
        # Must cancel stalled downloads
        assert ".cancel()" in source
        # Old hardcoded timeout must be gone
        assert "asyncio.wait_for" not in source
        assert "timeout=120" not in source


class TestUploadFlowIntegration:
    """Test the upload flow."""

    def test_upload_to_tg_builds_caption(self):
        """upload_to_tg should use _build_caption."""
        import inspect

        from VideoEncoder.utils.uploads.telegram import upload_to_tg

        source = inspect.getsource(upload_to_tg)
        assert "_build_caption" in source

    def test_upload_video_has_parse_mode_none(self):
        """upload_video should use parse_mode=None for raw HTML."""
        import inspect

        from VideoEncoder.utils.uploads.telegram import upload_video

        source = inspect.getsource(upload_video)
        assert "parse_mode=None" in source

    def test_upload_handles_none_resp(self):
        """upload_video should handle None resp gracefully."""
        import inspect

        from VideoEncoder.utils.uploads.telegram import upload_video

        source = inspect.getsource(upload_video)
        assert "resp.link if resp else None" in source or "if resp" in source


class TestCallbackFlowIntegration:
    """Test callback handling."""

    def test_callbacks_import_existing_quality(self):
        """callbacks_.py should import send_existing_quality."""
        source_path = os.path.join(os.path.dirname(__file__), "..", "VideoEncoder", "plugins", "callbacks_.py")
        with open(source_path) as f:
            source = f.read()
        assert "send_existing_quality" in source

    def test_callbacks_handle_eq_prefix(self):
        """callbacks_.py should handle eq# prefix."""
        source_path = os.path.join(os.path.dirname(__file__), "..", "VideoEncoder", "plugins", "callbacks_.py")
        with open(source_path) as f:
            source = f.read()
        assert "eq#" in source

    def test_callbacks_pass_original_message(self):
        """Callbacks should pass original_message to send_existing_quality."""
        source_path = os.path.join(os.path.dirname(__file__), "..", "VideoEncoder", "plugins", "callbacks_.py")
        with open(source_path) as f:
            source = f.read()
        assert "original_message" in source


class TestStatusIntegration:
    """Test status display."""

    def test_status_shows_phase(self):
        """Status should show Downloading or Encoding phase."""
        import inspect

        from VideoEncoder.plugins.status import _get_phase_and_progress

        source = inspect.getsource(_get_phase_and_progress)
        assert "Encoding" in source
        assert "Downloading" in source

    def test_status_shows_progress_bar(self):
        """Status should show progress bar with percentage."""
        import inspect

        from VideoEncoder.plugins.status import _get_phase_and_progress

        source = inspect.getsource(_get_phase_and_progress)
        assert "█" in source
        assert "%" in source

    def test_status_read_duration_from_status_json(self):
        """Status should read duration from the per-task status file."""
        import inspect

        from VideoEncoder.plugins.status import _get_phase_and_progress

        source = inspect.getsource(_get_phase_and_progress)
        assert 'f"status_{uid}.json"' in source
        assert '"duration"' in source


class TestDefaultsIntegration:
    """Test that new_user defaults match requirements."""

    def test_new_user_defaults(self):
        from VideoEncoder.utils.database.database import Database

        db = Database.__new__(Database)
        user = db.new_user(123)
        assert user["resolution"] == "480"
        assert user["preset"] == "medium"
        assert user["bitrate"] == "96"
        assert user["sample"] == "48K"
        assert user["extensions"] == "MP4"
        assert user["audio"] == "opus"
        assert user["crf"] == 28
        assert user["hevc"] is True


import asyncio
import os
from unittest.mock import AsyncMock

from VideoEncoder.utils.encoding import encode


def _make_test_video(path):
    import subprocess as sp

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x240:rate=24:duration=2",
        "-pix_fmt",
        "yuv420p",
        path,
    ]
    sp.run(cmd, check=True, capture_output=True, timeout=60)


def _patch_db(monkeypatch):
    db = AsyncMock()
    db.get_extensions.return_value = "MKV"
    db.get_all_settings.return_value = {
        "extensions": "MKV",
        "hevc": True,
        "tune": "film",
        "cabac": True,
        "reframe": "",
        "bits": False,  # 8-bit default
        "crf": 28,
        "frame": "",
        "aspect": False,
        "preset": "medium",
        "metadata": False,
        "hardsub": False,
        "subtitles": False,
        "resolution": "480",
        "watermark": False,
        "motion_watermark": False,
        "motion_opacity": "50",
        "sample": "48K",
        "bitrate": "96",
        "audio": "opus",
        "channels": "2.0",
    }
    db.set_crf.return_value = None
    monkeypatch.setattr("VideoEncoder.utils.encoding.db", db)
    return db


class _User:
    id = 12345
    first_name = "tester"


class _Msg:
    class _Chat:
        id = 123

    id = 5
    chat = _Chat()
    from_user = _User()
    reply_to_message = None


class _Status:
    id = 999

    async def edit(self, *a, **kw):
        return None


class TestRealEncodeE2E:
    """Real end-to-end encode: generate a video and run the actual encode() pipeline."""

    def test_real_encode_produces_output(self, monkeypatch, tmp_path):
        _patch_db(monkeypatch)
        src = str(tmp_path / "input.mp4")
        out_dir = str(tmp_path / "enc")
        os.makedirs(out_dir, exist_ok=True)
        _make_test_video(src)
        monkeypatch.setattr("VideoEncoder.utils.encoding.encode_dir", out_dir)

        message = _Msg()
        status = _Status()

        result = asyncio.run(encode(src, message, status))

        assert result is not None, "encode() returned None (encoding failed)"
        assert os.path.isfile(result), f"output not created: {result}"
        assert os.path.getsize(result) > 0, "output is 0 bytes"

    def test_real_encode_drops_undecodable_audio(self, monkeypatch, tmp_path, media):
        """CI 38357639426: an ``apac`` track made ffmpeg exit 2 with no output.

        encode() must probe the input and drop tracks it cannot decode, so
        the file still gets a (video-only) output instead of a hard failure.
        """
        _patch_db(monkeypatch)
        out_dir = str(tmp_path / "enc")
        os.makedirs(out_dir, exist_ok=True)
        monkeypatch.setattr("VideoEncoder.utils.encoding.encode_dir", out_dir)
        monkeypatch.setattr("VideoEncoder.utils.encoding.download_dir", str(tmp_path))

        result = asyncio.run(encode(str(media.apac_mov()), _Msg(), _Status()))

        assert result is not None, "encode() returned None (undecodable audio killed the encode)"
        assert os.path.getsize(result) > 0
        assert media.count_streams(result, "a") == 0
