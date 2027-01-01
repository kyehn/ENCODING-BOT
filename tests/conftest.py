"""Conftest: set env vars and mock heavy dependencies BEFORE any import."""

import os
import sys
from unittest.mock import MagicMock

# ── Step 1: Set env vars BEFORE any VideoEncoder import ──
os.environ.setdefault("DATABASE_PATH", "/tmp/encoding_bot_test/bot.db")
os.environ.setdefault("API_ID", "12345")
os.environ.setdefault("API_HASH", "test_hash")
os.environ.setdefault("BOT_TOKEN", "test:token")
os.makedirs("VideoEncoder/utils/extras", exist_ok=True)


# ── Step 2: Create real classes for pyrogram.types FIRST ──
class _InlineKeyboardButton:
    def __init__(self, text, callback_data=None, url=None):
        self.text = text
        self.callback_data = callback_data
        self.url = url


class _InlineKeyboardMarkup:
    def __init__(self, inline_keyboard=None):
        self.inline_keyboard = inline_keyboard or []


class _Message:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


class _CallbackQuery:
    pass


# ── Step 3: Mock ALL unavailable packages + deep submodules ──
_MOCK = [
    # pyrogram
    "pyrogram",
    "pyrogram.errors",
    "pyrogram.enums",
    "pyrogram.filters",
    "pyrogram.handlers",
    "pyrogram.client",
    "pyrogram.raw",
    "pyrogram.raw.functions",
    "pyrogram.raw.types",
    "pyrogram.raw.base",
    "pyrogram.methods",
    "pyrogram.methods.messages",
    "pyrogram.methods.advanced",
    "pyrogram.methods.advanced.save_file",
    "pyrogram.session",
    "pyrogram.errors.exceptions",
    "pyrogram.errors.exceptions.bad_request_400",
    # bs4/psutil are mocked; httpx is REAL (helper.py's SSRF guard and the
    # _PinnedIPTransport subclass need genuine httpx classes)
    "bs4",
    "psutil",
]

for name in _MOCK:
    if name not in sys.modules:
        sys.modules[name] = MagicMock()

# ── Step 4: Set pyrogram.types with REAL classes BEFORE any import ──
_types_mock = MagicMock()
_types_mock.InlineKeyboardButton = _InlineKeyboardButton
_types_mock.InlineKeyboardMarkup = _InlineKeyboardMarkup
_types_mock.Message = _Message
_types_mock.CallbackQuery = _CallbackQuery
sys.modules["pyrogram.types"] = _types_mock

# Make pyrogram.filters.command a passthrough decorator
sys.modules["pyrogram"].filters = MagicMock()
sys.modules["pyrogram"].filters.command = lambda *a, **kw: lambda f: f


# Make Client a class with on_message that returns a decorator
class _MockClient:
    @staticmethod
    def on_message(*a, **kw):
        return lambda f: f

    @staticmethod
    def on_callback_query(*a, **kw):
        return lambda f: f

    def __init__(self, *a, **kw):
        pass

    async def start(self):
        pass

    async def stop(self):
        pass

    async def run(self):
        pass

    def __getattr__(self, name):
        return MagicMock()


sys.modules["pyrogram"].Client = _MockClient

# ── Step 5: Now it's safe to import VideoEncoder modules ──


# ── Step 6: ffmpeg-backed media fixtures ───────────────────────────────────
# Builders for small real containers, shared by the encode tests. Real
# files (not mocks) matter here: the audio-selection regression only shows
# up when ffmpeg actually refuses to decode a track.

import itertools
import shutil
import subprocess
from types import SimpleNamespace

import pytest

_FFMPEG = shutil.which("ffmpeg")
_FFPROBE = shutil.which("ffprobe")


def _ffmpeg_run(*args):
    subprocess.run([_FFMPEG, "-y", "-loglevel", "error", *args], check=True, capture_output=True, timeout=300)


def probe_codecs(path, stream_type="a", select=":0"):
    """Return the codec names of the selected streams (empty when none)."""
    out = subprocess.run(
        [
            _FFPROBE,
            "-v",
            "error",
            "-select_streams",
            f"{stream_type}{select}",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv=p=0",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout.decode()
    return [line for line in out.splitlines() if line.strip()]


def count_streams(path, stream_type="a"):
    """Return how many streams of the given type the file holds."""
    out = subprocess.run(
        [
            _FFPROBE,
            "-v",
            "error",
            "-select_streams",
            stream_type,
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout.decode()
    return len([line for line in out.splitlines() if line.strip()])


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """Return a factory that builds small media files with real ffmpeg."""
    if _FFMPEG is None or _FFPROBE is None:
        pytest.skip("ffmpeg/ffprobe not installed")

    root = tmp_path_factory.mktemp("media")
    counter = itertools.count()

    def video(seconds=2):
        path = root / f"v{next(counter)}.mp4"
        _ffmpeg_run(
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=320x240:rate=15:duration={seconds}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        )
        return path

    def audio(codec, seconds=2):
        path = root / f"a{next(counter)}.{'mov' if codec == 'alac' else 'm4a'}"
        _ffmpeg_run(
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            codec,
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "128k",
            str(path),
        )
        return path

    def mux(parts, name):
        """Stream-copy the video of the first part plus one audio track per rest."""
        args = [arg for part in parts for arg in ("-i", str(part))]
        maps = ["-map", "0:v"]
        for i in range(1, len(parts)):
            maps += ["-map", f"{i}:a"]
        out = root / name
        _ffmpeg_run(*args, *maps, "-c", "copy", str(out))
        return out

    def retag_apac(src):
        """Rewrite ALAC sample descriptions to the ``apac`` fourcc.

        ffmpeg refuses to *write* ``apac`` but happily *reads* the tag and
        then reports the audio stream with no ``codec_name`` — the exact
        shape that killed CI run 38357639426.
        """
        assert b"alac" in src.read_bytes(), "fixture must contain an ALAC track"
        dst = src.with_name(f"{src.stem}-apac{src.suffix}")
        dst.write_bytes(src.read_bytes().replace(b"alac", b"apac"))
        return dst

    def apac_mov():
        """Video + one undecodable ``apac`` audio track."""
        return retag_apac(mux([video(), audio("alac")], f"apac{next(counter)}.mov"))

    def mixed_mov():
        """Video + decodable AAC (index 1) + undecodable ``apac`` (index 2)."""
        return retag_apac(mux([video(), audio("aac"), audio("alac")], f"mixed{next(counter)}.mov"))

    def normal_mp4():
        """Video + one decodable AAC track."""
        return mux([video(), audio("aac")], f"normal{next(counter)}.mp4")

    return SimpleNamespace(
        video=video,
        audio=audio,
        mux=mux,
        retag_apac=retag_apac,
        apac_mov=apac_mov,
        mixed_mov=mixed_mov,
        normal_mp4=normal_mp4,
        probe_codecs=probe_codecs,
        count_streams=count_streams,
    )
