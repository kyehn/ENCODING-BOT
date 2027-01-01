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
