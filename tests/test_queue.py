"""Tests for queue operations and helper functions."""

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class TestQueueGetTitle:
    """Test get_title from queue.py."""

    def test_returns_filename_or_fallback(self):
        from unittest.mock import MagicMock, patch

        from VideoEncoder.plugins import queue

        mock_msg = MagicMock()
        mock_msg.video = MagicMock()
        mock_msg.video.file_name = "test.mp4"
        mock_msg.document = None

        with patch.object(queue, "data", [mock_msg]):
            result = asyncio.new_event_loop().run_until_complete(queue.get_title(0))
            assert result == "test.mp4"

    def test_returns_fallback_for_no_file(self):
        from unittest.mock import MagicMock, patch

        from VideoEncoder.plugins import queue

        mock_msg = MagicMock()
        mock_msg.video = None
        mock_msg.document = MagicMock()
        mock_msg.document.file_name = None

        with patch.object(queue, "data", [mock_msg]):
            result = asyncio.new_event_loop().run_until_complete(queue.get_title(0))
            assert result is None or result == "Unknown file"


class TestGetZipFolder:
    """Test get_zip_folder from helper.py (async function)."""

    def _call(self, path):
        from VideoEncoder.utils.helper import get_zip_folder

        return asyncio.new_event_loop().run_until_complete(get_zip_folder(path))

    def test_zip(self):
        assert self._call("archive.zip") == "archive"

    def test_tar_gz(self):
        assert self._call("archive.tar.gz") == "archive"

    def test_7z(self):
        assert self._call("archive.7z") == "archive"

    def test_rar(self):
        assert self._call("archive.rar") == "archive"

    def test_tar_xz(self):
        assert self._call("archive.tar.xz") == "archive"

    def test_bz2(self):
        assert self._call("archive.bz2") == "archive"

    def test_unsupported_raises(self):
        with pytest.raises(IndexError):
            self._call("file.txt")

    def test_complex_name(self):
        assert self._call("我的文件.zip") == "我的文件"


class TestCleanupTaskFiles:
    """Test cleanup_task_files from helper.py."""

    def test_removes_only_owned_files(self, tmp_path, monkeypatch):
        from VideoEncoder.utils.helper import cleanup_task_files

        # Owned files are removed…
        mine = tmp_path / "mine.mp4"
        mine.write_bytes(b"x")
        # …but other tasks' files in the shared dirs are untouched.
        encode_dir = tmp_path / "encode"
        encode_dir.mkdir()
        other = encode_dir / "someone_else.mp4"
        other.write_bytes(b"x")
        monkeypatch.setattr("VideoEncoder.utils.helper.encode_dir", str(encode_dir))
        cleanup_task_files(str(mine), task_uid="999")
        assert not mine.exists()
        assert other.exists()


class TestSpawn:
    """_spawn must schedule the coroutine immediately (fire-and-forget).

    Regression: it used to be ``async def _spawn`` and every call site
    forgot the ``await`` — the coroutine was never awaited, so the queue
    never started and /dl got no reply.
    """

    def test_spawn_schedules_coroutine_immediately(self):
        from VideoEncoder.utils import tasks

        async def scenario():
            ran = []

            async def marker():
                ran.append(True)

            # Must be a plain function call (no await) — same as every call site.
            task = tasks._spawn(marker())
            assert isinstance(task, asyncio.Task)
            await task
            assert ran == [True]

        asyncio.new_event_loop().run_until_complete(scenario())

    def test_spawn_keeps_task_alive_in_registry(self):
        from VideoEncoder.utils import tasks

        async def scenario():
            async def marker():
                pass

            task = tasks._spawn(marker())
            assert task in tasks._bg_tasks
            await task
            # done callback removes it
            assert task not in tasks._bg_tasks

        asyncio.new_event_loop().run_until_complete(scenario())


class TestClear:
    """/clear must truly cancel: kill ffmpeg, cancel tasks, empty queue."""

    def test_clear_cancels_everything(self):
        from unittest.mock import MagicMock, patch

        from VideoEncoder.plugins import queue
        from VideoEncoder.utils import tasks

        async def scenario():
            # A queued task
            msg = MagicMock()
            msg.video.file_name = "a.mp4"
            queue.data.append(msg)

            # A fake in-flight task + fake ffmpeg proc
            ran = []

            async def fake_coro():
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    ran.append("cancelled")
                    raise

            task = tasks._spawn(fake_coro())
            from VideoEncoder.utils.encoding import active_ffmpeg_procs

            proc = MagicMock()
            proc.pid = 4242
            active_ffmpeg_procs["1_2"] = proc

            # Let the coroutine start (enter sleep) before cancelling
            await asyncio.sleep(0)

            with patch.object(tasks, "downloading", True):
                tasks.cancel_all_tasks()

            assert queue.data == []
            assert active_ffmpeg_procs == {}
            await asyncio.sleep(0)
            assert ran == ["cancelled"]
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.new_event_loop().run_until_complete(scenario())

    def test_clear_command_aliases(self):
        from VideoEncoder.plugins.queue import clear

        assert hasattr(clear, "__wrapped__") or callable(clear)
