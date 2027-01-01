import asyncio
import json
import math
import multiprocessing
import os
import re
import signal
import subprocess
import time

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .. import LOGGER, download_dir, encode_dir, encode_progress
from .database.access_db import db
from .display_progress import TimeFormatter, humanbytes

CPU_COUNT = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else multiprocessing.cpu_count()
# Safe thread count: leave 1 core free for OS, cap at ~0.5GB RAM per thread
_total_ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") if hasattr(os, "sysconf") else 4 * 1024**3
_ram_gb = max(2, _total_ram / (1024**3))
SAFE_THREADS = max(1, min(CPU_COUNT - 1 if CPU_COUNT > 1 else 1, int(_ram_gb / 0.5)))
ENCODING_TIMEOUT = 3600
# Telegram throttles msg.edit (messages.EditMessage flood control). Editing
# the progress line every polling cycle exhausts the quota and pyrogram then
# sleeps 30s at a time, so edits are spaced out and de-duplicated.
PROGRESS_EDIT_INTERVAL = 5.0
# Cap concurrent ffmpeg encodes so N users can't exhaust CPU/RAM.
# One active encode per ~2 cores keeps the bot responsive.
ENCODE_CONCURRENCY = max(1, min(SAFE_THREADS, 2))
# Registered live ffmpeg processes (task_uid -> process) so cancel can
# actually kill the right encode without touching other users' jobs
active_ffmpeg_procs: dict[str, asyncio.subprocess.Process] = {}


def is_media_file_valid(filepath: str) -> bool:
    """Return True only if ffprobe can read a real container from the file.

    Guards against truncated downloads: a half-written MP4 (missing moov
    atom) passes size checks but fails the probe, so we fail early instead
    of letting ffmpeg churn and produce a 0-byte output.
    """
    try:
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=format_name",
                "-of",
                "default=nokey=1:noprint_wrappers=1",
                filepath,
            ],
            capture_output=True,
            timeout=30,
            check=True,
        )
        # ffprobe exit 0 => a real container was read (video or audio-only).
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError, OSError):
        # Non-zero exit means ffprobe could not parse a container (e.g.
        # "moov atom not found"). Timeouts/missing binaries also count as
        # unreadable — fail safe rather than queueing a doomed encode.
        return False


def get_codec(filepath, channel="v:0"):
    try:
        output = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                channel,
                "-show_entries",
                "stream=codec_name,codec_tag_string",
                "-of",
                "default=nokey=1:noprint_wrappers=1",
                filepath,
            ],
            timeout=30,
        )
        return output.decode("utf-8").split()
    except subprocess.CalledProcessError as e:
        LOGGER.error(f"ffprobe failed for {filepath}: {e}")
        return []
    except Exception as e:
        LOGGER.error(f"ffprobe exception for {filepath}: {e}")
        return []


def get_media_streams(filepath):
    try:
        cmd = ["ffprobe", "-hide_banner", "-print_format", "json", "-show_streams", filepath]
        output = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=30)
        return json.loads(output.decode("utf-8")).get("streams", [])
    except Exception as e:
        LOGGER.error(f"Failed to get media streams: {e}")
        return []


# ffprobe reports the codec of a track it cannot decode under one of these
# names, depending on the ffmpeg build and the requested output: QuickTime's
# "apac" ALAC tag has no ``codec_name`` in the full ``-show_streams`` JSON,
# and comes back as "unknown" ("none" on older builds) when only that entry
# is requested. Mapping such a track into ffmpeg's filtergraph aborts the
# whole encode with "Decoding requested, but no decoder found for: none" ->
# "Error opening output files: Invalid argument", so it is dropped instead.
UNDECODABLE_AUDIO_CODECS = {"", "unknown", "none", "bin_data", "data", "null"}


def get_decodable_audio_indices(filepath) -> list[int]:
    """Absolute input indices of the audio streams ffmpeg can actually decode.

    Returns [] when nothing is decodable (including when probing fails), so
    the caller emits a video-only encode rather than one that dies on the
    first audio track.
    """
    indices = []
    for stream in get_media_streams(filepath):
        if stream.get("codec_type") != "audio":
            continue
        codec = str(stream.get("codec_name") or "").strip().lower()
        if codec in UNDECODABLE_AUDIO_CODECS:
            LOGGER.warning(f"Skipping undecodable audio stream {stream.get('index')} (codec={codec!r}) in {filepath}")
            continue
        indices.append(int(stream["index"]))
    return indices


async def extract_subs(filepath, msg):

    path, _ = os.path.splitext(filepath)
    check = await asyncio.to_thread(get_codec, filepath, "s:0")
    if check == [] or "pgs" in check:
        return None
    uid = f"{msg.chat.id}_{msg.id}"
    output = os.path.join(encode_dir, uid + ".ass")
    # Run extraction in a per-task private dir so attachments/fonts never
    # leak into the project root and concurrent tasks stay isolated
    task_dir = os.path.join(download_dir, uid)
    os.makedirs(task_dir, exist_ok=True)

    def _run():
        subprocess.run(
            ["ffmpeg", "-y", "-i", filepath, "-map", "s:0", output],
            timeout=600,
            check=True,
            cwd=task_dir,
        )
        # mkvextract might not be in PATH on Windows, handle gracefully
        try:
            subprocess.run(
                ["mkvextract", "attachments", filepath, *[str(i) for i in range(1, 41)]],
                timeout=600,
                capture_output=True,
            )
        except FileNotFoundError:
            LOGGER.warning("mkvextract not found, skipping attachments extraction.")
        except Exception as e:
            LOGGER.error(f"mkvextract failed: {e}")

        # Try to install extracted subtitle fonts
        try:
            font_dir = os.path.expanduser("~/.fonts")
            os.makedirs(font_dir, exist_ok=True)
            if os.name != "nt":
                subprocess.run(
                    [
                        "find",
                        ".",
                        "-maxdepth",
                        "1",
                        "-type",
                        "f",
                        "(",
                        "-name",
                        "*.ttf",
                        "-o",
                        "-name",
                        "*.otf",
                        "-o",
                        "-name",
                        "*.ttc",
                        "-o",
                        "-name",
                        "*.woff",
                        "-o",
                        "-name",
                        "*.woff2",
                        ")",
                        "-exec",
                        "mv",
                        "{}",
                        font_dir,
                        "+",
                    ],
                    capture_output=True,
                    timeout=30,
                )
                subprocess.run(["fc-cache", "-f", font_dir], capture_output=True, timeout=30)
        except Exception as e:
            LOGGER.warning(f"Font moving failed: {e}")

    try:
        await asyncio.to_thread(_run)
        return output
    except Exception as e:
        LOGGER.error(f"Extract subs failed: {e}")
        return None


_X264_TUNES = {"film", "animation", "grain", "fastdecode", "zerolatency", "stillimage", "psnr", "ssim"}
_PRESETS = {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}
_SCALE_FILTERS = {
    "1080": r"-vf scale=if(gt(iw\,ih)\,-2\,min(iw\,1080)):if(gt(iw\,ih)\,min(ih\,1080)\,-2):force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
    "720": r"-vf scale=if(gt(iw\,ih)\,-2\,min(iw\,720)):if(gt(iw\,ih)\,min(ih\,720)\,-2):force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
    "576": r"-vf scale=if(gt(iw\,ih)\,-2\,min(iw\,576)):if(gt(iw\,ih)\,min(ih\,576)\,-2):force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
    "480": r"-vf scale=if(gt(iw\,ih)\,-2\,min(iw\,480)):if(gt(iw\,ih)\,min(ih\,480)\,-2):force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
}
_AUDIO_CODECS = {
    "dd": "ac3",
    "aac": "aac",
    "vorbis": "libvorbis",
    "alac": "alac",
    "opus": "libopus",
}
_BITRATES = {
    "400": "-b:a 400k",
    "320": "-b:a 320k",
    "256": "-b:a 256k",
    "224": "-b:a 224k",
    "192": "-b:a 192k",
    "160": "-b:a 160k",
    "128": "-b:a 128k",
    "96": "-b:a 96k",
    "64": "-b:a 64k",
    "48": "-b:a 48k",
}
_CHANNELS = {
    "1.0": "-rematrix_maxval 1.0 -ac 1",
    "2.0": "-rematrix_maxval 1.0 -ac 2",
    "2.1": "-rematrix_maxval 1.0 -ac 3",
    "5.1": "-rematrix_maxval 1.0 -ac 6",
    "7.1": "-rematrix_maxval 1.0 -ac 8",
}


def _video_codec_opts(*, x265, tune, cbb, rf, bits, crf, fr, ap, preset):
    """Pure builder for video codec/preset/frame option strings."""
    codec = "-c:v libx265" if x265 else "-c:v libx264"
    tunevideo = "" if (x265 or tune not in _X264_TUNES) else f"-tune {tune}"
    cabac = "-coder 1" if cbb else "-coder 0"
    reframe = {"4": "-refs 4", "8": "-refs 8", "16": "-refs 16"}.get(rf, "")
    if bits:
        codec += " -pix_fmt yuv420p10le"
        profile = "main10" if x265 else "high10"
    else:
        codec += " -pix_fmt yuv420p"
        profile = "main"
    Crf = f"-crf {crf}"
    frame = {
        "ntsc": "-r ntsc",
        "pal": "-r pal",
        "film": "-r film",
        "23.976": "-r 24000/1001",
        "30": "-r 30",
        "60": "-r 60",
    }.get(fr, "")
    aspect = "-aspect 16:9" if ap else ""
    preset_opt = f"-preset {preset}" if preset in _PRESETS else "-preset medium"
    return codec, tunevideo, cabac, reframe, profile, Crf, frame, aspect, preset_opt


def _video_map_opts(x265, profile, cabac, reframe, ex):
    """Map/chapter/metadata options; hvc1 tag only for MP4+HEVC."""
    if x265:
        hvc1 = " -tag:v hvc1" if ex == "MP4" else ""
        return f"-profile:v {profile}{hvc1}  -map 0:v? -map_chapters 0 -map_metadata 0"
    return f"{cabac} {reframe} -profile:v {profile}  -map 0:v? -map_chapters 0 -map_metadata 0"


def _escape_filter_path(path: str) -> str:
    """Escape a file path for use inside an ffmpeg filtergraph.

    ``:`` and ``'`` are filtergraph special characters; a path containing
    them would otherwise break the -vf argument. ffmpeg escapes are
    backslash-based, so forward slashes are fine to leave as-is.
    """
    return path.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def _filter_opts(*, res, watermark_on, hardsub, subs_path, motion, motion_opacity):
    """Build the -vf filter chain (scale + watermark + hardsubs + motion)."""
    watermark = _SCALE_FILTERS.get(res, "")
    watermark_ass = os.path.abspath("VideoEncoder/utils/extras/watermark.ass")
    if watermark_on:
        watermark += "-vf " if res == "OG" else ","
        watermark += f"subtitles={_escape_filter_path(watermark_ass)}"
    if hardsub:
        if res == "OG":
            watermark += "," if watermark_on else "-vf "
        else:
            watermark += ","
        watermark += f"subtitles={_escape_filter_path(os.path.abspath(subs_path))}"
    if motion:
        alpha = {"50": "80", "75": "40", "100": "00"}.get(motion_opacity, "80")
        motion_text = "Watermark"
        ass_file = watermark_ass
        if os.path.exists(ass_file):
            with open(ass_file, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("Title:"):
                        motion_text = line.replace("Title:", "").strip()
                        break
        motion_ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: MotionStyle,Arial,48,&H{alpha}FFFFFF,&H000000FF,&H{alpha}000000,&H{alpha}000000,0,0,0,0,100,100,0,0,1,2,1,2,10,10,20,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:59:59.99,MotionStyle,,0,0,0,Banner;10;0;50,{motion_text}
"""
        motion_ass_file = os.path.abspath("VideoEncoder/utils/extras/motion.ass")
        with open(motion_ass_file, "w", encoding="utf-8") as f:
            f.write(motion_ass_content)
        m_filter = f"subtitles={_escape_filter_path(motion_ass_file)}"
        watermark = f"-vf {m_filter}" if watermark == "" else f"{watermark},{m_filter}"
    return watermark


def _audio_opts(*, audio_present, a, sample, bitrate, audio_map, channels_setting, audio_indices=None):
    """Build audio codec/map/channel options.

    ``audio_indices`` lists the input audio streams ffmpeg can decode (see
    :func:`get_decodable_audio_indices`). Passing ``None`` keeps the blanket
    ``-map 0:a?`` behaviour for callers that have no probe result.
    """
    if not audio_present:
        return "", ""

    if audio_indices is None:
        map_indices = None
    else:
        map_indices = list(audio_indices)
        if not map_indices:
            return "", ""
        if audio_map:
            kept = [idx for idx in audio_map if idx in map_indices]
            if kept:
                map_indices = kept
            else:
                LOGGER.warning(f"No requested audio track is decodable; using all decodable tracks {map_indices}")

    bitrate_opt = _BITRATES.get(bitrate, "")
    codec = _AUDIO_CODECS.get(a)
    if codec is None:
        audio_opts = "-c:a copy"
    elif codec == "libopus":
        audio_opts = f"-c:a {codec} -vbr on {sample} {bitrate_opt}"
    else:
        audio_opts = f"-c:a {codec} {sample} {bitrate_opt}"
    if map_indices is None:
        audio_opts += " -map 0:a?"
    else:
        audio_opts += "".join(f" -map 0:{idx}" for idx in map_indices)
    if audio_map:
        audio_opts = f"{audio_opts} -disposition:a:0 default"
    if "-c:a copy" in audio_opts:
        return audio_opts, ""
    # Sources with non-monotonic timestamps make libopus abort with
    # "Queue input is backward in time"; async resampling rewrites the PTS
    # sequence so the encoder gets a strictly increasing one.
    audio_opts += " -af aresample=async=1:first_pts=0"
    return audio_opts, _CHANNELS.get(channels_setting, "")


def _assemble_command(parts, progress, filepath):
    """Assemble the ffmpeg argv from option strings (pure)."""
    command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-progress", progress, "-y", "-i", filepath]
    order = (
        "codec",
        "preset",
        "frame",
        "tunevideo",
        "aspect",
        "video_opts",
        "crf",
        "sws",
        "watermark",
        "metadata",
        "subtitles",
        "audio_opts",
        "channels",
        "finish",
        "faststart",
    )
    for key in order:
        command.extend(parts[key].split())
    return command


async def _start_ffmpeg(command, output_filepath, uid):
    """Start ffmpeg, optionally wrapped in a systemd-run scope with a memory
    cap (70% of RAM, clamped 2-8 GiB). Falls back to a direct process."""
    systemd_cmd = None
    try:
        import os as _os

        if _os.path.exists("/run/systemd/system"):
            probe = subprocess.run(["systemd-run", "--user", "--scope", "true"], capture_output=True, timeout=5)
            if probe.returncode == 0:
                try:
                    mem_bytes = _os.sysconf("SC_PAGE_SIZE") * _os.sysconf("SC_PHYS_PAGES")
                    mem_gib = max(2, min(8, int(mem_bytes / (1024**3) * 0.7)))
                except Exception:
                    mem_gib = 4
                systemd_cmd = ["systemd-run", "--user", "--scope", "-p", f"MemoryMax={mem_gib}G"]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        systemd_cmd = None

    exec_cmd = [*systemd_cmd, *command, output_filepath] if systemd_cmd else [*command, output_filepath]
    try:
        proc = await asyncio.create_subprocess_exec(
            *exec_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError:
        proc = await asyncio.create_subprocess_exec(
            *command,
            output_filepath,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    active_ffmpeg_procs[uid] = proc
    return proc


async def encode(filepath, message, msg, audio_map=None):
    # Globally-unique task id: message.id alone is only unique per chat
    uid = f"{message.chat.id}_{message.id}"
    user_id = message.from_user.id

    # --- Collect settings in one DB read (~20 fields, was 20 round-trips) ---
    s = await db.get_all_settings(user_id)
    x265 = s["hevc"]
    ex = s["extensions"]
    path, _ = os.path.splitext(filepath)
    name = os.path.basename(path)
    ext = ex.lower() if ex in ("MP4", "AVI") else "mkv"
    output_filepath = os.path.join(encode_dir, f"{uid}_{name}.{ext}")
    subtitles_path = os.path.join(encode_dir, uid + ".ass")

    progress = os.path.join(download_dir, f"process_{uid}.txt")
    with open(progress, "w"):
        pass

    if output_filepath == filepath:
        LOGGER.error(f"Output path same as input: {filepath}")
        return None

    video_i = await asyncio.to_thread(get_codec, filepath, "v:0")
    tune = s["tune"]
    cbb = s["cabac"]
    rf = s["reframe"]
    bits = s["bits"]
    crf = s["crf"]
    if crf is None:
        crf = 28
        await db.set_crf(user_id, crf=crf)
    fr = s["frame"]
    ap = s["aspect"]
    preset = s["preset"]
    metadata_on = s["metadata"]
    hardsub = s["hardsub"]
    subtitles_on = s["subtitles"]
    res = s["resolution"]
    watermark_on = s["watermark"]
    motion = s["motion_watermark"]
    motion_opacity = s["motion_opacity"] if motion else None
    sr = s["sample"]
    bit = s["bitrate"]
    audio = s["audio"]
    channels_setting = s["channels"]

    # --- Build option strings (pure) ---
    codec, tunevideo, cabac, reframe, profile, Crf, frame, aspect, preset_opt = _video_codec_opts(
        x265=x265, tune=tune, cbb=cbb, rf=rf, bits=bits, crf=crf, fr=fr, ap=ap, preset=preset
    )
    if video_i == []:
        # No video stream: drop the video codec entirely (audio-only input)
        codec = ""
    video_opts = _video_map_opts(x265, profile, cabac, reframe, ex)

    sample = {"44.1K": "-ar 44100", "48K": "-ar 48000"}.get(sr, "")
    subs_i = await asyncio.to_thread(get_codec, filepath, "s:0")
    if subs_i == []:
        subtitles = ""
    elif subtitles_on:
        if hardsub:
            subtitles = ""
        elif ex == "MP4":
            subtitles = "-c:s mov_text -c:t copy -map 0:t? -map 0:s?"
        elif ex == "AVI":
            subtitles = ""
        else:
            subtitles = "-c:s copy -c:t copy -map 0:t? -map 0:s?"
    else:
        subtitles = ""

    watermark = _filter_opts(
        res=res,
        watermark_on=watermark_on,
        hardsub=hardsub,
        subs_path=subtitles_path,
        motion=motion,
        motion_opacity=motion_opacity,
    )

    audio_indices = await asyncio.to_thread(get_decodable_audio_indices, filepath)
    audio_opts, channels = _audio_opts(
        audio_present=bool(audio_indices),
        a=audio,
        sample=sample,
        bitrate=bit,
        audio_map=audio_map,
        channels_setting=channels_setting,
        audio_indices=audio_indices,
    )

    metadata = (
        "-metadata title=VideoEncoder -metadata:s:v title=VideoEncoder -metadata:s:a title=VideoEncoder"
        if metadata_on
        else ""
    )

    finish = f"-threads {SAFE_THREADS}"
    sws = "-sws_flags lanczos"
    faststart = "-movflags +faststart" if ex == "MP4" else ""

    parts = {
        "codec": codec,
        "tunevideo": tunevideo,
        "cabac": cabac,
        "reframe": reframe,
        "profile": profile,
        "crf": Crf,
        "frame": frame,
        "aspect": aspect,
        "preset": preset_opt,
        "video_opts": video_opts,
        "sws": sws,
        "watermark": watermark,
        "metadata": metadata,
        "subtitles": subtitles,
        "audio_opts": audio_opts,
        "channels": channels,
        "finish": finish,
        "faststart": faststart,
    }
    command = _assemble_command(parts, progress, filepath)
    LOGGER.info(f"FFmpeg cmd: threads={SAFE_THREADS} cmd={' '.join(command)} {output_filepath}")

    try:
        proc = await _start_ffmpeg(command, output_filepath, uid)
        # Progress Bar
        await handle_progress(proc, msg, message, filepath)
        # Wait for the subprocess to finish
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=ENCODING_TIMEOUT)
        except TimeoutError:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
            LOGGER.error(f"FFmpeg timed out after {ENCODING_TIMEOUT}s (pid={proc.pid})")
            if os.path.isfile(progress):
                os.remove(progress)
            return None
        e_response = stderr.decode(errors="replace").strip()
        t_response = stdout.decode(errors="replace").strip()
        if e_response:
            # x265/libav write their [info] banner to stderr even on success,
            # so logging every stderr byte as ERROR buried the two real
            # failures under nine lines of encoder noise. A non-zero exit is
            # the error signal, and then the tail carries the actionable
            # "Error opening output files" line.
            if proc.returncode:
                LOGGER.error(f"FFmpeg failed (rc={proc.returncode}): {e_response[-1500:]}")
            else:
                LOGGER.info(f"FFmpeg stderr: {e_response[:500]}")
        if t_response:
            LOGGER.info(f"FFmpeg stdout: {t_response[:500]}")
        if os.path.isfile(progress):
            os.remove(progress)

        if proc.returncode:
            LOGGER.error(f"Encoding failed: ffmpeg exited with {proc.returncode}")
            if os.path.isfile(output_filepath):
                os.remove(output_filepath)
            return None

        if not os.path.isfile(output_filepath) or os.path.getsize(output_filepath) == 0:
            LOGGER.error(f"Encoding failed: {output_filepath} not created or is 0 bytes.")
            if os.path.isfile(output_filepath):
                os.remove(output_filepath)
            return None

        return output_filepath
    finally:
        active_ffmpeg_procs.pop(uid, None)


def get_thumbnail(in_filename, path, ttl):
    out_filename = os.path.join(path, str(time.time()) + ".jpg")
    try:
        # ffmpeg -ss <ttl> -i <in_filename> -vframes 1 -y <out_filename>
        command = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "warning",
            "-ss",
            str(ttl),
            "-i",
            in_filename,
            "-vframes",
            "1",
            "-y",
            out_filename,
        ]
        subprocess.run(command, check=True, capture_output=True, timeout=30)
        if os.path.isfile(out_filename):
            return out_filename
        LOGGER.warning(f"Thumbnail file not created: {out_filename}")
        return None
    except subprocess.CalledProcessError as e:
        LOGGER.warning(
            f"Thumbnail generation failed (CalledProcessError): {e.stderr.decode().strip() if e.stderr else e}"
        )
        return None
    except Exception as e:
        LOGGER.warning(f"Thumbnail generation failed: {e}")
        return None


def get_duration(filepath):
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            filepath,
        ]
        output = subprocess.check_output(cmd).decode("utf-8").strip()
        return int(float(output))
    except Exception as e:
        LOGGER.warning(f"ffprobe duration failed: {e}")
    return 0


def get_width_height(filepath):
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            filepath,
        ]
        output = subprocess.check_output(cmd).decode("utf-8").strip()
        width, height = map(int, output.split("x"))
        return width, height
    except Exception as e:
        LOGGER.warning(f"ffprobe width/height failed: {e}")
    return (1280, 720)


def parse_ffmpeg_progress(text):
    """Parse the raw text of an ffmpeg -progress log.

    Returns (frame, fps, speed, out_time_us, ended). Shared by
    handle_progress (live encode loop) and status.py (panel rendering) so
    the two never drift apart.
    """
    frames = re.findall(r"frame=(\d+)", text)
    time_vals = re.findall(r"out_time_ms=(\d+)", text)
    progs = re.findall(r"progress=(\w+)", text)
    speeds = re.findall(r"speed=(\d+\.?\d*)", text)
    fpss = re.findall(r"fps=(\d+\.?\d*)", text)
    return (
        int(frames[-1]) if frames else 0,
        fpss[-1] if fpss else "0",
        speeds[-1] if speeds else "1",
        int(time_vals[-1]) if time_vals else 0,
        bool(progs and progs[-1] == "end"),
    )


async def handle_progress(proc, msg, message, filepath):
    compression_start = time.time()
    LOGGER.info(f"ffmpeg started: pid={proc.pid}, threads={CPU_COUNT}")

    uid = f"{message.chat.id}_{message.id}"
    original_size = os.path.getsize(filepath) if os.path.isfile(filepath) else 0

    status = os.path.join(download_dir, f"status_{uid}.json")
    statusMsg = {
        "running": True,
        "message": msg.id,
        "user": message.from_user.id,
        "pid": proc.pid,
        "uid": uid,
    }
    with open(status, "w") as f:
        json.dump(statusMsg, f, indent=2)

    total_time = await asyncio.to_thread(get_duration, filepath) or 1

    # Save duration to status.json so /status can show encoding percentage
    with open(status, "r+") as f:
        status_data = json.load(f)
        status_data["duration"] = total_time
        status_data["original_size"] = original_size
        f.seek(0)
        json.dump(status_data, f, indent=2)
        f.truncate()

    # Populate encode_progress immediately so /status shows encoding phase
    encode_progress[uid] = {
        "pct": 0,
        "fps": "0",
        "speed": "0",
        "frame": 0,
        "threads": SAFE_THREADS,
        "eta": "-",
    }
    last_frame = 0
    stalled_cycles = 0
    last_edit = 0.0
    last_pct = -1
    while proc.returncode is None:
        await asyncio.sleep(3)

        progress_path = os.path.join(download_dir, f"process_{uid}.txt")
        if not os.path.isfile(progress_path):
            await asyncio.sleep(1)
            continue
        try:
            with open(progress_path) as file:
                text = file.read()
        except Exception:
            await asyncio.sleep(1)
            continue

        current_frame, fps_val, speed_val, time_us, ended = parse_ffmpeg_progress(text)

        if current_frame == last_frame:
            stalled_cycles += 1
        else:
            stalled_cycles = 0
        last_frame = current_frame

        if ended:
            LOGGER.info("ffmpeg progress: end")
            break

        if stalled_cycles >= 10:
            # No new frames for 30s — the encode is wedged, not just slow.
            # Kill the whole process group so encode()'s wait() returns
            # non-zero and the job fails loudly instead of queueing forever.
            LOGGER.error(f"ffmpeg stalled (pid={proc.pid}): no new frames for 30s, frame={current_frame}; killing")
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.kill()
                except Exception:
                    pass
            break

        elapsed = time_us / 1_000_000
        if elapsed > 0 and total_time > 0:
            pct = min(100, math.floor(elapsed * 100 / total_time))
            remaining = (total_time - elapsed) / max(float(speed_val), 0.1)
            eta = TimeFormatter(math.floor(remaining)) if remaining > 0 else "-"
        else:
            pct = 0
            eta = "-"

        elapsed_str = TimeFormatter(time.time() - compression_start)
        bar_len = min(10, pct // 10)
        progress_bar = "".join(["█"] * bar_len) + "".join(["░"] * (10 - bar_len))

        # Populate encode_progress for /status command
        uid = f"{message.chat.id}_{message.id}"
        encode_progress[uid] = {
            "pct": pct,
            "fps": fps_val,
            "speed": speed_val,
            "frame": current_frame,
            "threads": SAFE_THREADS,
            "eta": eta,
        }

        # Telegram rate-limits edits (messages.EditMessage flood control):
        # one every 3s trips it and pyrogram then stalls 30s at a time.
        # Throttle to one edit per PROGRESS_EDIT_INTERVAL and skip no-ops.
        now = time.time()
        if pct == last_pct or now - last_edit < PROGRESS_EDIT_INTERVAL:
            continue

        last_edit = now
        last_pct = pct
        stats = (
            f"<b>Encoding Video:</b> {pct}%\n"
            f"{progress_bar}\n"
            f"• FPS: {fps_val}  • Speed: {speed_val}x\n"
            f"• Size: {humanbytes(original_size)}  • Threads: {SAFE_THREADS}\n"
            f"• Elapsed: {elapsed_str}  • ETA: {eta}"
        )
        try:
            await msg.edit(
                text=stats,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("Cancel", callback_data="cancel"),
                            InlineKeyboardButton("Stats", callback_data="stats"),
                        ]
                    ]
                ),
            )
        except Exception:
            pass
