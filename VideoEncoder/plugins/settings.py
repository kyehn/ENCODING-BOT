from pyrogram import Client, filters
from pyrogram.types import Message

from .. import owner
from ..utils.database.access_db import db
from ..utils.database.add_user import AddUserToDatabase
from ..utils.helper import check_chat
from ..utils.settings import OpenSettings


@Client.on_message(filters.command("reset"))
async def reset(bot: Client, update: Message):
    c = await check_chat(update)
    if not c:
        return
    await db.delete_user(update.from_user.id)
    await db.add_user(update.from_user.id)
    await update.reply(text="Settings reset successfully")


@Client.on_message(filters.command("settings"))
async def settings_handler(bot: Client, event: Message):
    c = await check_chat(event)
    if not c:
        return
    await AddUserToDatabase(bot, event)
    editable = await event.reply_text("Please Wait ...")
    await OpenSettings(editable, user_id=event.from_user.id)


@Client.on_message(filters.command("vset"))
async def settings_viewer(bot: Client, event: Message):
    c = await check_chat(event)
    if c is None:
        return
    await AddUserToDatabase(bot, event)
    # User ID — non-owners can only view their own settings
    if event.from_user.id not in owner and (event.reply_to_message or len(event.command) != 1):
        await event.reply_text("You can only view your own settings.")
        return
    if event.reply_to_message:
        user_id = event.reply_to_message.from_user.id
    elif not event.reply_to_message and len(event.command) == 1:
        user_id = event.from_user.id
    else:
        user_id = int(event.text.split(None, 1)[1])

    # Reframe
    rf = await db.get_reframe(user_id)
    if rf == "4":
        reframe = "4"
    elif rf == "8":
        reframe = "8"
    elif rf == "16":
        reframe = "16"
    else:
        reframe = "Pass"

    # Frame
    fr = await db.get_frame(user_id)
    if fr == "ntsc":
        frame = "NTSC"
    elif fr == "pal":
        frame = "PAL"
    elif fr == "film":
        frame = "FILM"
    elif fr == "23.976":
        frame = "23.976"
    elif fr == "30":
        frame = "30"
    elif fr == "60":
        frame = "60"
    else:
        frame = "Source"

    # Preset, CRF and Resolution
    p = await db.get_preset(user_id)
    pre = (
        p.capitalize()
        if p in {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}
        else "Medium"
    )

    crf = await db.get_crf(user_id)

    r = await db.get_resolution(user_id)
    res = {"OG": "Source", "1080": "𝟷𝟶𝟾𝟶𝙿", "720": "𝟽𝟸𝟶𝙿", "576": "𝟻𝟽𝟼𝙿", "480": "𝟺𝟾𝟶𝙿"}.get(r, "Source")

    # Extension
    ex = await db.get_extensions(user_id)
    if ex == "MP4":
        extensions = "MP4"
    elif ex == "MKV":
        extensions = "MKV"
    else:
        extensions = "AVI"

    # Audio
    a = await db.get_audio(user_id)
    if a == "dd":
        audio = "AC3"
    elif a == "aac":
        audio = "AAC"
    elif a == "vorbis":
        audio = "VORBIS"
    elif a == "alac":
        audio = "ALAC"
    elif a == "opus":
        audio = "OPUS"
    else:
        audio = "Source"

    bit = await db.get_bitrate(user_id)
    if bit in ("400", "320", "256", "224", "192", "160", "128", "96", "64", "48"):
        bitrate = f"{bit}K"
    else:
        bitrate = "Source"

    sr = await db.get_samplerate(user_id)
    if sr == "44.1K":
        sample = "44.1kHz"
    elif sr == "48K":
        sample = "48kHz"
    else:
        sample = "Source"

    ch = await db.get_channels(user_id)
    if ch == "1.0":
        channels = "Mono"
    elif ch == "2.0":
        channels = "Stereo"
    elif ch == "2.1":
        channels = "2.1"
    elif ch == "5.1":
        channels = "5.1"
    elif ch == "7.1":
        channels = "7.1"
    else:
        channels = "Source"

    m = await db.get_metadata_w(user_id)
    if m:
        metadata = "VideoEncoder"
    else:
        metadata = "change session!"

    # Reply Text
    tun = await db.get_tune(user_id)
    tune_label = tun.capitalize() if tun in {"film", "animation", "grain", "fastdecode", "zerolatency"} else "None"
    vset = f"""<b>Encode Settings:</b>

<b>📹 Video Settings</b>
Format : {extensions}
Quality: {res}
Codec: {"H265" if ((await db.get_hevc(user_id)) is True) else "H264"}
Aspect: {"16:9" if ((await db.get_aspect(user_id)) is True) else "Source"}
Reframe: {reframe} | FPS: {frame}
Tune: {tune_label}
Preset: {pre}
Bits: {"10" if ((await db.get_bits(user_id)) is True) else "8"} | CRF: {crf}
CABAC: {"☑️" if ((await db.get_cabac(user_id)) is True) else ""}

<b>📜 Subtitles Settings</b>
Hardsub {"☑️" if ((await db.get_hardsub(user_id)) is True) else ""} | Softsub {"☑️" if ((await db.get_subtitles(user_id)) is True) else ""}

<b>©️ Watermark Settings</b>
Metadata: {metadata}
Video {"☑️" if ((await db.get_watermark(user_id)) is True) else ""} | Motion {"☑️" if ((await db.get_motion_watermark(user_id)) is True) else ""} (Opacity: {await db.get_motion_opacity(user_id)}%)

<b>🔊 Audio Settings</b>
Codec: {audio}
Sample Rate : {sample}
Bit Rate: {bitrate}
Channels: {channels}
"""
    await event.reply_text(vset)
