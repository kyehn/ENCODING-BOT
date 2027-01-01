"""SQLite-backed persistence for the bot.

Replaces the former MongoDB (motor) backend with a zero-external-service
SQLite database. The public API of :class:`Database` is unchanged, so all
callers in ``plugins/`` and ``utils/`` keep working as-is.

Schema:
    users (id INTEGER PRIMARY KEY, settings TEXT)
        One row per Telegram user; ``settings`` holds the full user
        settings document as JSON (same shape as ``new_user``).
"""

import asyncio
import datetime
import json

import aiosqlite


class Database:
    def __init__(self, path):
        self.path = path
        self._lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._conn = None

    # ── Connection management ──────────────────────────────────────

    async def _init(self):
        """Lazily open the connection and create tables (idempotent)."""
        if self._conn is not None:
            return
        async with self._lock:
            if self._conn is not None:
                return
            conn = await aiosqlite.connect(self.path)
            conn.row_factory = aiosqlite.Row
            await conn.execute("CREATE TABLE IF NOT EXISTS users (  id INTEGER PRIMARY KEY,  settings TEXT NOT NULL)")
            await conn.commit()
            self._conn = conn

    async def close(self):
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ── Low-level helpers ──────────────────────────────────────────

    async def _find_user(self, id):
        await self._init()
        async with self._conn.execute("SELECT settings FROM users WHERE id = ?", (int(id),)) as cur:
            row = await cur.fetchone()
        return json.loads(row["settings"]) if row else None

    async def _upsert_user(self, id, settings):
        await self._init()
        await self._conn.execute(
            "INSERT INTO users (id, settings) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET settings = excluded.settings",
            (int(id), json.dumps(settings)),
        )
        await self._conn.commit()

    def new_user(self, id):
        return dict(
            id=id,
            join_date=datetime.date.today().isoformat(),
            extensions="MP4",
            hevc=True,
            aspect=False,
            cabac=True,
            reframe="pass",
            tune="film",
            frame="source",
            audio="opus",
            sample="48K",
            bitrate="96",
            # 8-bit default: HEVC main profile plays everywhere (Telegram
            # mobile/web, browsers). 10-bit main10 is opt-in via /settings
            # for users who need the extra gradient precision.
            bits=False,
            channels="source",
            preset="medium",
            metadata=True,
            hardsub=False,
            watermark=False,
            subtitles=True,
            resolution="480",
            upload_as_doc=False,
            crf=28,
            resize=False,
            thumbnail=None,
            motion_watermark=False,
            motion_opacity="50",
        )

    async def add_user(self, id):
        if not await self.is_user_exist(id):
            user = self.new_user(id)
            await self._upsert_user(int(id), user)

    async def is_user_exist(self, id):
        return await self._find_user(int(id)) is not None

    async def total_users_count(self):
        await self._init()
        async with self._conn.execute("SELECT COUNT(*) AS n FROM users") as cur:
            row = await cur.fetchone()
        return row["n"]

    async def delete_user(self, user_id):
        await self._init()
        await self._conn.execute("DELETE FROM users WHERE id = ?", (int(user_id),))
        await self._conn.commit()

    async def _get_user(self, id):
        user = await self._find_user(int(id))
        if not user:
            await self.add_user(int(id))
            user = await self._find_user(int(id))
        return user

    async def _get_field(self, id, key, default):
        user = await self._get_user(int(id))
        return user.get(key, default)

    async def get_all_settings(self, id):
        """Fetch the user's whole settings dict in one DB read.

        Encoding pulls ~20 fields per job; reading them one by one meant 20
        serialized aiosqlite round-trips per encode. Callers can still use
        individual get_* helpers when they need a single field.
        """
        user = await self._get_user(int(id))
        defaults = self.new_user(int(id))
        merged = dict(defaults)
        merged.update({k: v for k, v in user.items() if v is not None})
        return merged

    async def _set_field(self, id, key, value):
        await self._init()
        # Read-modify-write is not atomic across awaits: serialize writers so
        # concurrent updates to different fields of the same user never clobber
        # each other (the old MongoDB $set was field-level atomic).
        async with self._write_lock:
            user = await self._find_user(int(id))
            if user is None:
                user = self.new_user(int(id))
            user[key] = value
            await self._upsert_user(int(id), user)

    # Telegram Related

    # Upload As Doc
    async def set_upload_as_doc(self, id, upload_as_doc):
        await self._set_field(id, "upload_as_doc", upload_as_doc)

    async def get_upload_as_doc(self, id):
        return await self._get_field(id, "upload_as_doc", False)

    # Encoding Settings

    # Resize
    async def set_resize(self, id, resize):
        await self._set_field(id, "resize", resize)

    async def get_resize(self, id):
        return await self._get_field(id, "resize", False)

    # Frame
    async def set_frame(self, id, frame):
        await self._set_field(id, "frame", frame)

    async def get_frame(self, id):
        return await self._get_field(id, "frame", "source")

    # Convert To 720p
    async def set_resolution(self, id, resolution):
        await self._set_field(id, "resolution", resolution)

    async def get_resolution(self, id):
        return await self._get_field(id, "resolution", "480")

    # Video Bits
    async def set_bits(self, id, bits):
        await self._set_field(id, "bits", bits)

    async def get_bits(self, id):
        return await self._get_field(id, "bits", False)

    # Copy Subtitles
    async def set_subtitles(self, id, subtitles):
        await self._set_field(id, "subtitles", subtitles)

    async def get_subtitles(self, id):
        return await self._get_field(id, "subtitles", True)

    # Sample rate
    async def set_samplerate(self, id, sample):
        await self._set_field(id, "sample", sample)

    async def get_samplerate(self, id):
        return await self._get_field(id, "sample", "48K")

    # Extensions
    async def set_extensions(self, id, extensions):
        await self._set_field(id, "extensions", extensions)

    async def get_extensions(self, id):
        return await self._get_field(id, "extensions", "MP4")

    # Bit rate
    async def set_bitrate(self, id, bitrate):
        await self._set_field(id, "bitrate", bitrate)

    async def get_bitrate(self, id):
        return await self._get_field(id, "bitrate", "96")

    # Reframe
    async def set_reframe(self, id, reframe):
        await self._set_field(id, "reframe", reframe)

    async def get_reframe(self, id):
        return await self._get_field(id, "reframe", "pass")

    # Audio Codec
    async def set_audio(self, id, audio):
        await self._set_field(id, "audio", audio)

    async def get_audio(self, id):
        return await self._get_field(id, "audio", "opus")

    # Audio Channels
    async def set_channels(self, id, channels):
        await self._set_field(id, "channels", channels)

    async def get_channels(self, id):
        return await self._get_field(id, "channels", "source")

    # Metadata Watermark
    async def set_metadata_w(self, id, metadata):
        await self._set_field(id, "metadata", metadata)

    async def get_metadata_w(self, id):
        return await self._get_field(id, "metadata", True)

    # Watermark
    async def set_watermark(self, id, watermark):
        await self._set_field(id, "watermark", watermark)

    async def get_watermark(self, id):
        return await self._get_field(id, "watermark", False)

    # Motion Watermark
    async def set_motion_watermark(self, id, motion):
        await self._set_field(id, "motion_watermark", motion)

    async def get_motion_watermark(self, id):
        return await self._get_field(id, "motion_watermark", False)

    # Motion Opacity
    async def set_motion_opacity(self, id, opacity):
        await self._set_field(id, "motion_opacity", opacity)

    async def get_motion_opacity(self, id):
        return await self._get_field(id, "motion_opacity", "50")

    # Preset
    async def set_preset(self, id, preset):
        await self._set_field(id, "preset", preset)

    async def get_preset(self, id):
        return await self._get_field(id, "preset", "medium")

    # Hard Sub
    async def set_hardsub(self, id, hardsub):
        await self._set_field(id, "hardsub", hardsub)

    async def get_hardsub(self, id):
        return await self._get_field(id, "hardsub", False)

    # HEVC
    async def set_hevc(self, id, hevc):
        await self._set_field(id, "hevc", hevc)

    async def get_hevc(self, id):
        return await self._get_field(id, "hevc", True)

    # Tune
    async def set_tune(self, id, tune):
        await self._set_field(id, "tune", tune)

    async def get_tune(self, id):
        return await self._get_field(id, "tune", "film")

    # CABAC
    async def set_cabac(self, id, cabac):
        await self._set_field(id, "cabac", cabac)

    async def get_cabac(self, id):
        return await self._get_field(id, "cabac", True)

    # Aspect ratio
    async def set_aspect(self, id, aspect):
        await self._set_field(id, "aspect", aspect)

    async def get_aspect(self, id):
        return await self._get_field(id, "aspect", False)

    # CRF
    async def get_crf(self, id):
        return await self._get_field(id, "crf", 28)

    async def set_crf(self, id, crf):
        await self._set_field(id, "crf", crf)

    # Thumbnail
    async def set_thumbnail(self, id, thumbnail):
        await self._set_field(id, "thumbnail", thumbnail)

    async def get_thumbnail(self, id):
        return await self._get_field(id, "thumbnail", None)
