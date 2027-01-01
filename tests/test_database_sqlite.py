"""Real end-to-end tests for the SQLite-backed Database (replaces MongoDB)."""

import asyncio
import os
import tempfile

import pytest

from VideoEncoder.utils.database.database import Database


@pytest.fixture
def db_path():
    fd, path = tempfile.mkstemp(prefix="encbot_db_", suffix=".db")
    os.close(fd)
    os.remove(path)
    yield path
    if os.path.exists(path):
        os.remove(path)


def run(coro):
    return asyncio.run(coro)


def test_new_user_defaults(db_path):
    db = Database(db_path)
    user = db.new_user(123)
    assert user["resolution"] == "480"
    assert user["preset"] == "medium"
    assert user["bitrate"] == "96"
    assert user["sample"] == "48K"
    assert user["extensions"] == "MP4"
    assert user["audio"] == "opus"
    assert user["crf"] == 28
    assert user["hevc"] is True
    assert user["bits"] is False  # 8-bit compatibility baseline
    assert user["cabac"] is True
    assert user["tune"] == "film"


def test_user_lifecycle_and_settings_roundtrip(db_path):
    async def scenario():
        db = Database(db_path)
        assert not await db.is_user_exist(123)
        await db.add_user(123)
        assert await db.is_user_exist(123)
        assert await db.total_users_count() == 1

        # defaults before any set
        assert await db.get_resolution(123) == "480"
        assert await db.get_audio(123) == "opus"
        assert await db.get_crf(123) == 28
        assert await db.get_preset(123) == "medium"
        assert await db.get_hevc(123) is True
        assert await db.get_tune(123) == "film"

        # set -> get round-trips for representative fields
        await db.set_resolution(123, "720")
        await db.set_audio(123, "opus")
        await db.set_crf(123, 24)
        await db.set_thumbnail(123, "file_id_abc")
        await db.set_hevc(123, True)
        assert await db.get_resolution(123) == "720"
        assert await db.get_audio(123) == "opus"
        assert await db.get_crf(123) == 24
        assert await db.get_thumbnail(123) == "file_id_abc"
        assert await db.get_hevc(123) is True

        # clearing thumbnail back to None
        await db.set_thumbnail(123, None)
        assert await db.get_thumbnail(123) is None

        # set on a user that never ran /start initializes from new_user
        await db.set_hevc(456, True)
        assert await db.get_hevc(456) is True
        assert await db.get_resolution(456) == "480"
        assert await db.is_user_exist(456)

        # enumeration + delete
        assert await db.total_users_count() == 2
        await db.delete_user(123)
        assert not await db.is_user_exist(123)
        assert await db.total_users_count() == 1
        await db.close()

    run(scenario())


def test_persistence_across_reconnect(db_path):
    async def scenario():
        db = Database(db_path)
        await db.set_hevc(456, True)
        await db.close()

        # fresh instance reads the same file
        db2 = Database(db_path)
        assert await db2.get_hevc(456) is True
        assert await db2.total_users_count() == 1
        await db2.close()

    run(scenario())
