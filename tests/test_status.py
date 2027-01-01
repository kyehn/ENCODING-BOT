"""Tests for status display (status.py)."""

import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestGetPhaseAndProgress:
    """Test _get_phase_and_progress from status.py."""

    def _call(self):
        from VideoEncoder.plugins.status import _get_phase_and_progress

        # Isolate from module-level progress dicts polluted by other tests
        with (
            patch("VideoEncoder.plugins.status.encode_progress", {}),
            patch("VideoEncoder.plugins.status.download_progress", {}),
        ):
            return _get_phase_and_progress()

    def test_no_process_file_means_downloading(self):
        """Without any process files, phase should be Downloading."""
        with (
            patch("VideoEncoder.plugins.status.glob.glob", return_value=[]),
            patch("VideoEncoder.plugins.status.os.path.isfile", return_value=False),
        ):
            phase, progress = self._call()
            assert "Downloading" in phase

    def test_with_process_file_means_encoding(self):
        """With a per-task process file, phase should be Encoding."""
        import io

        mock_text = "frame=100\nfps=25.0\nspeed=2.5x\nout_time_ms=4000000\nprogress=continue"
        proc_path = "/tmp/encbot/dl/process_123_5.txt"

        def _open_side(path, *a, **k):
            if str(path).endswith(".json"):
                return io.StringIO('{"duration": 100}')
            return io.StringIO(mock_text)

        with (
            patch("VideoEncoder.plugins.status.os.path.isfile", return_value=True),
            patch("VideoEncoder.plugins.status.glob.glob", return_value=[proc_path]),
            patch("VideoEncoder.plugins.status.os.path.getmtime", return_value=1.0),
            patch("builtins.open", side_effect=_open_side),
            patch("VideoEncoder.plugins.status.download_dir", "/tmp/encbot/dl"),
        ):
            phase, progress = self._call()
            assert "Encoding" in phase


class TestGetTaskInfo:
    """Test _get_task_info from status.py."""

    def _call(self, task_msg):
        from VideoEncoder.plugins.status import _get_task_info

        return _get_task_info(task_msg)

    def test_dl_command_shows_telegram_download(self):
        msg = MagicMock()
        msg.text = "/dl"
        msg.caption = None
        msg.from_user = MagicMock()
        msg.from_user.first_name = "Test"
        msg.from_user.id = 123
        msg.video = MagicMock()
        msg.video.file_name = "test.mp4"
        msg.document = None
        msg.reply_to_message = None
        msg.forward_origin = MagicMock()
        msg.forward_origin.sender_user = None
        msg.forward_origin.sender_chat = None
        msg.forward_origin.sender_name = None
        result = self._call(msg)
        assert "Telegram Download" in result
        assert "test.mp4" in result

    def test_ddl_command_shows_direct_download(self):
        msg = MagicMock()
        msg.text = "/ddl https://example.com/v.mp4"
        msg.caption = None
        msg.from_user = MagicMock()
        msg.from_user.first_name = "User"
        msg.from_user.id = 456
        msg.video = None
        msg.document = None
        msg.reply_to_message = None
        msg.forward_origin = MagicMock()
        msg.forward_origin.sender_user = None
        msg.forward_origin.sender_chat = None
        msg.forward_origin.sender_name = None
        result = self._call(msg)
        assert "Direct Download" in result

    def test_source_info_from_forward(self):
        msg = MagicMock()
        msg.text = "/dl"
        msg.caption = None
        msg.from_user = MagicMock()
        msg.from_user.first_name = "User"
        msg.from_user.id = 789
        msg.video = MagicMock()
        msg.video.file_name = "v.mp4"
        msg.document = None
        msg.reply_to_message = None
        msg.forward_origin = MagicMock()
        msg.forward_origin.type = "CHANNEL"
        chat = MagicMock()
        chat.title = "Source Channel"
        chat.username = "srcch"
        msg.forward_origin.chat = chat
        msg.forward_origin.message_id = 123
        result = self._call(msg)
        assert "Source Channel" in result
        assert "srcch" in result

    def test_user_link_present(self):
        msg = MagicMock()
        msg.text = "/dl"
        msg.caption = None
        msg.from_user = MagicMock()
        msg.from_user.first_name = "Tester"
        msg.from_user.id = 42
        msg.video = MagicMock()
        msg.video.file_name = "x.mp4"
        msg.document = None
        msg.reply_to_message = None
        msg.forward_origin = MagicMock()
        msg.forward_origin.sender_user = None
        msg.forward_origin.sender_chat = None
        msg.forward_origin.sender_name = None
        result = self._call(msg)
        assert "tg://user?id=42" in result
        assert "Tester" in result


class TestBuildStatusMsg:
    """Test _build_status_msg from status.py."""

    def test_no_tasks(self):
        from VideoEncoder.plugins.status import _build_status_msg

        with (
            patch("VideoEncoder.plugins.status.data", []),
            patch("VideoEncoder.plugins.status.cpu_percent", return_value=50.0),
            patch("VideoEncoder.plugins.status.virtual_memory") as mock_mem,
            patch("VideoEncoder.plugins.status.disk_usage") as mock_disk,
            patch("VideoEncoder.plugins.status.net_io_counters") as mock_net,
            patch("VideoEncoder.plugins.status.time", return_value=1000000),
        ):
            mock_mem.return_value.percent = 60.0
            mock_disk.return_value.free = 100 * 1024**3
            mock_net.return_value.bytes_sent = 1000
            mock_net.return_value.bytes_recv = 2000
            result = _build_status_msg()
            assert "System Status" in result
            assert "No Active Tasks" in result
            assert "CPU" in result
            assert "RAM" in result


def mock_open(text):
    """Return mock open() that reads specific text."""
    from unittest.mock import mock_open as _mock_open

    return _mock_open(read_data=text)


class TestActiveTasks:
    """/status must show tasks that left the queue (encode/upload phases)."""

    def _call(self):
        from VideoEncoder.plugins.status import _build_status_msg

        return _build_status_msg()

    def test_encoding_task_shown_via_active_tasks(self):

        uid = "1_5"
        with (
            patch("VideoEncoder.plugins.status.data", []),
            patch(
                "VideoEncoder.plugins.status.active_tasks",
                {
                    uid: {
                        "phase": "encoding",
                        "name": "movie.mp4",
                        "task_type": "Telegram Download",
                        "user_id": 42,
                        "user_name": "Alice",
                        "source": None,
                    },
                },
            ),
            patch(
                "VideoEncoder.plugins.status.encode_progress",
                {
                    uid: {"pct": 50, "fps": "25", "speed": "2.5", "frame": 100, "threads": 8, "eta": "-"},
                },
            ),
            patch("VideoEncoder.plugins.status.download_progress", {}),
            patch("VideoEncoder.plugins.status.upload_progress", {}),
            patch("VideoEncoder.plugins.status.cpu_percent", return_value=50.0),
            patch("VideoEncoder.plugins.status.virtual_memory") as mock_mem,
            patch("VideoEncoder.plugins.status.disk_usage") as mock_disk,
            patch("VideoEncoder.plugins.status.net_io_counters") as mock_net,
            patch("VideoEncoder.plugins.status.time", return_value=1000000),
        ):
            mock_mem.return_value.percent = 60.0
            mock_disk.return_value.free = 100 * 1024**3
            mock_net.return_value.bytes_sent = 1000
            mock_net.return_value.bytes_recv = 2000
            result = self._call()
            assert "<b>Active Tasks:</b> 1" in result
            assert "Encoding" in result
            assert "movie.mp4" in result
            assert "50%" in result

    def test_uploading_task_shown_via_active_tasks(self):

        uid = "1_6"
        with (
            patch("VideoEncoder.plugins.status.data", []),
            patch(
                "VideoEncoder.plugins.status.active_tasks",
                {
                    uid: {
                        "phase": "uploading",
                        "name": "movie.mp4",
                        "task_type": "Telegram Download",
                        "user_id": 42,
                        "user_name": "Alice",
                        "source": None,
                    },
                },
            ),
            patch("VideoEncoder.plugins.status.encode_progress", {}),
            patch("VideoEncoder.plugins.status.download_progress", {}),
            patch("VideoEncoder.plugins.status.upload_progress", {uid: 73}),
            patch("VideoEncoder.plugins.status.cpu_percent", return_value=50.0),
            patch("VideoEncoder.plugins.status.virtual_memory") as mock_mem,
            patch("VideoEncoder.plugins.status.disk_usage") as mock_disk,
            patch("VideoEncoder.plugins.status.net_io_counters") as mock_net,
            patch("VideoEncoder.plugins.status.time", return_value=1000000),
        ):
            mock_mem.return_value.percent = 60.0
            mock_disk.return_value.free = 100 * 1024**3
            mock_net.return_value.bytes_sent = 1000
            mock_net.return_value.bytes_recv = 2000
            result = self._call()
            assert "<b>Active Tasks:</b> 1" in result
            assert "Uploading" in result
            assert "73%" in result
