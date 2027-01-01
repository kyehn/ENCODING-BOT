import asyncio

from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from .. import LOGGER
from .database.access_db import db


def _panel(name):
    """Wrap a settings-panel renderer with uniform error handling.

    Retries on FloodWait (Telegram rate limit), ignores MessageNotModified
    (editing a message to identical content), and surfaces other failures
    in-place on the message. Four panels shared this boilerplate verbatim.
    """

    def decorator(func):
        async def wrapper(event: Message, user_id: int):
            while True:
                try:
                    return await func(event, user_id)
                except FloodWait as e:
                    await asyncio.sleep(e.x)  # retry after the required wait
                except MessageNotModified:
                    return None
                except Exception as e:
                    LOGGER.error(f"Error in {name}: {e}")
                    try:
                        await event.edit(f"An error occurred in {name}: {e}")
                    except Exception:
                        pass
                    return None

        wrapper.__name__ = func.__name__
        wrapper.__doc__ = func.__doc__
        return wrapper

    return decorator


# Settings
@_panel("OpenSettings")
async def OpenSettings(event: Message, user_id: int):
    await event.edit(
        text="Settings of the Bot<a href='https://ibb.co/RGx4RmDg'>!</a>",
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Video", callback_data="VideoSettings"),
                    InlineKeyboardButton("Audio", callback_data="AudioSettings"),
                ],
                [
                    InlineKeyboardButton("Extras", callback_data="ExtraSettings"),
                    InlineKeyboardButton("Close", callback_data="closeMeh"),
                ],
            ]
        ),
    )


# Video Settings
@_panel("VideoSettings")
async def VideoSettings(event: Message, user_id: int):
    ex = await db.get_extensions(user_id)
    if ex == "MP4":
        extensions = "MP4"
    elif ex == "MKV":
        extensions = "MKV"
    elif ex == "AVI":
        extensions = "AVI"
    else:
        extensions = "MP4"

    p = await db.get_preset(user_id)
    pre = (
        p.capitalize()
        if p in {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}
        else "Medium"
    )

    tun = await db.get_tune(user_id)
    tune_label = tun.capitalize() if tun in {"film", "animation", "grain", "fastdecode", "zerolatency"} else "None"

    crf = await db.get_crf(user_id)

    r = await db.get_resolution(user_id)
    if r == "OG":
        res = "Source"
    elif r == "1080":
        res = "1080p"
    elif r == "720":
        res = "720p"
    elif r == "576":
        res = "576p"
    elif r == "480":
        res = "480p"
    else:
        res = "Source"

    # Reframe
    rf = await db.get_reframe(user_id)
    if rf == "4":
        reframe = "4"
    elif rf == "8":
        reframe = "8"
    elif rf == "16":
        reframe = "16"
    elif rf == "pass":
        reframe = "Pass"
    else:
        reframe = "Pass"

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
    elif fr == "source":
        frame = "Source"
    else:
        frame = "Source"

    await event.edit(
        text="Here's Your Video Settings<a href='https://ibb.co/RGx4RmDg'>:</a>",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Basic Settings", callback_data="Watermark")],
                [
                    InlineKeyboardButton(f"Ext: {extensions} ", callback_data="triggerextensions"),
                    InlineKeyboardButton(
                        f"Bits: {'10' if ((await db.get_bits(user_id)) is True) else '8'}",
                        callback_data="triggerBits",
                    ),
                ],
                [
                    InlineKeyboardButton(
                        f"Codec: {'H265' if ((await db.get_hevc(user_id)) is True) else 'H264'}",
                        callback_data="triggerHevc",
                    ),
                    InlineKeyboardButton(f"CRF: {crf}", callback_data="triggerCRF"),
                ],
                [
                    InlineKeyboardButton("Quality", callback_data="Watermark"),
                    InlineKeyboardButton(f"{res}", callback_data="triggerResolution"),
                ],
                [
                    InlineKeyboardButton("Tune (H264)", callback_data="Watermark"),
                    InlineKeyboardButton(f"{tune_label}", callback_data="triggertune"),
                ],
                [InlineKeyboardButton("Advanced Settings", callback_data="Watermark")],
                [
                    InlineKeyboardButton("Preset", callback_data="Watermark"),
                    InlineKeyboardButton(f"{pre}", callback_data="triggerPreset"),
                ],
                [
                    InlineKeyboardButton(f"FPS: {frame}", callback_data="triggerframe"),
                    InlineKeyboardButton(
                        f"Aspect: {'16:9' if ((await db.get_aspect(user_id)) is True) else 'Source'}",
                        callback_data="triggeraspect",
                    ),
                ],
                [
                    InlineKeyboardButton(
                        f"CABAC {'☑️' if ((await db.get_cabac(user_id)) is True) else ''}",
                        callback_data="triggercabac",
                    ),
                    InlineKeyboardButton(f"Reframe: {reframe}", callback_data="triggerreframe"),
                ],
                [InlineKeyboardButton("Back", callback_data="OpenSettings")],
            ]
        ),
    )


@_panel("AudioSettings")
async def AudioSettings(event: Message, user_id: int):
    a = await db.get_audio(user_id)
    if a == "dd":
        audio = "AC3"
    elif a == "aac":
        audio = "AAC"
    elif a == "opus":
        audio = "OPUS"
    elif a == "vorbis":
        audio = "VORBIS"
    elif a == "alac":
        audio = "ALAC"
    elif a == "copy":
        audio = "Source"
    else:
        audio = "None"

    bit = await db.get_bitrate(user_id)
    if bit in ("400", "320", "256", "224", "192", "160", "128", "96", "64", "48"):
        bitrate = f"{bit}k"
    elif bit == "source":
        bitrate = "Source"
    else:
        bitrate = "Source"

    sr = await db.get_samplerate(user_id)
    if sr == "44.1K":
        sample = "44.1kHz"
    elif sr == "48K":
        sample = "48kHz"
    elif sr == "source":
        sample = "Source"
    else:
        sample = "Source"

    c = await db.get_channels(user_id)
    if c == "1.0":
        channels = "Mono"
    elif c == "2.0":
        channels = "Stereo"
    elif c == "2.1":
        channels = "2.1"
    elif c == "5.1":
        channels = "5.1"
    elif c == "7.1":
        channels = "7.1"
    elif c == "source":
        channels = "Source"
    else:
        channels = "Source"

    await event.edit(
        text="Here's Your Audio Settings<a href='https://ibb.co/RGx4RmDg'>:</a>",
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Codec", callback_data="Watermark"),
                    InlineKeyboardButton(f"{audio}", callback_data="triggerAudioCodec"),
                ],
                [
                    InlineKeyboardButton("Channels", callback_data="Watermark"),
                    InlineKeyboardButton(f"{channels}", callback_data="triggerAudioChannels"),
                ],
                [
                    InlineKeyboardButton("Sample Rate", callback_data="Watermark"),
                    InlineKeyboardButton(f"{sample}", callback_data="triggersamplerate"),
                ],
                [
                    InlineKeyboardButton("Bitrate", callback_data="Watermark"),
                    InlineKeyboardButton(f"{bitrate}", callback_data="triggerbitrate"),
                ],
                [InlineKeyboardButton("Back", callback_data="OpenSettings")],
            ]
        ),
    )


@_panel("ExtraSettings")
async def ExtraSettings(event: Message, user_id: int):
    await event.edit(
        text="Here's Your Extra Settings<a href='https://ibb.co/RGx4RmDg'>:</a>",
        reply_markup=InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("Subtitles Settings", callback_data="Watermark")],
                [
                    InlineKeyboardButton(
                        f"Hardsub {'☑️' if ((await db.get_hardsub(user_id)) is True) else ''}",
                        callback_data="triggerHardsub",
                    ),
                    InlineKeyboardButton(
                        f"Copy {'☑️' if ((await db.get_subtitles(user_id)) is True) else ''}",
                        callback_data="triggerSubtitles",
                    ),
                ],
                [InlineKeyboardButton("Upload Settings", callback_data="Watermark")],
                [
                    InlineKeyboardButton(
                        f"{'Document' if ((await db.get_upload_as_doc(user_id)) is True) else 'Video'}",
                        callback_data="triggerUploadMode",
                    )
                ],
                [InlineKeyboardButton("Watermark Settings", callback_data="Watermark")],
                [
                    InlineKeyboardButton(
                        f"Metadata {'☑️' if ((await db.get_metadata_w(user_id)) is True) else ''}",
                        callback_data="triggerMetadata",
                    ),
                    InlineKeyboardButton(
                        f"Video {'☑️' if ((await db.get_watermark(user_id)) is True) else ''}",
                        callback_data="triggerVideo",
                    ),
                ],
                [
                    InlineKeyboardButton(
                        f"Motion {'☑️' if ((await db.get_motion_watermark(user_id)) is True) else ''}",
                        callback_data="triggerMotion",
                    ),
                    InlineKeyboardButton(
                        f"Opacity: {await db.get_motion_opacity(user_id)}%", callback_data="triggerOpacity"
                    ),
                ],
                [InlineKeyboardButton("Back", callback_data="OpenSettings")],
            ]
        ),
    )
