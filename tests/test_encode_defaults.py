"""Default encoding parameters must be aggressive (H.265, 8-bit main, CRF 28,
medium preset, Opus audio) AND actually shrink the file.

8-bit main is the compatibility baseline: HEVC main profile decodes on
Telegram mobile/web and browsers. 10-bit main10 stays available as an
opt-in /settings toggle (gradient precision), never the default.

These tests assert the wiring in encoding.py (source-level) and run a real
ffmpeg encode with the exact default parameter set (integration-level).
"""

import shutil
import subprocess

import pytest

ffmpeg = shutil.which("ffmpeg")
if ffmpeg is None:
    pytest.skip("ffmpeg not installed", allow_module_level=True)


# ---------------------------------------------------------------------------
# Source-level: the parameter mapping logic must contain the aggressive bits
# ---------------------------------------------------------------------------


def _read_encoding_source():
    from pathlib import Path

    return Path("VideoEncoder/utils/encoding.py").read_text(encoding="utf-8")


def test_hevc_default_profile_main_hvc1():
    src = _read_encoding_source()
    # 8-bit pixel format + matching main profile (10-bit stays opt-in)
    assert 'codec += " -pix_fmt yuv420p10le"' in src
    assert 'codec += " -pix_fmt yuv420p"' in src
    assert 'profile = "main10" if x265 else "high10"' in src
    assert 'profile = "main"' in src
    # hvc1 tag for Telegram/iOS HEVC playback (MP4 only, inside x265 branch)
    assert '" -tag:v hvc1" if ex == "MP4" else ""' in src


def test_bits_defaults_to_8bit():
    import inspect as _inspect

    from VideoEncoder.utils.database import database

    src = _inspect.getsource(database.Database.get_bits)
    assert "False" in src


def test_x265_ignores_tune_and_h264_whitelist():
    src = _read_encoding_source()
    # x265 has no tune parameter — must be skipped entirely
    assert "(x265 or tune not in _X264_TUNES)" in src
    assert '"film", "animation", "grain", "fastdecode", "zerolatency"' in src


def test_crf_zero_is_valid_and_default_is_28():
    src = _read_encoding_source()
    assert "if crf is None:" in src
    assert "crf = 28" in src
    assert "await db.set_crf(user_id, crf=crf)" in src


def test_full_preset_ladder():
    src = _read_encoding_source()
    assert '"ultrafast", "superfast", "veryfast", "faster", "fast"' in src
    assert '"medium", "slow", "slower", "veryslow"' in src


def test_faststart_and_lanczos():
    src = _read_encoding_source()
    assert 'faststart = "-movflags +faststart" if ex == "MP4" else ""' in src
    assert 'sws = "-sws_flags lanczos"' in src


def test_opus_low_bitrates_supported():
    src = _read_encoding_source()
    assert '"96": "-b:a 96k"' in src
    assert '"64": "-b:a 64k"' in src
    assert '"48": "-b:a 48k"' in src


# ---------------------------------------------------------------------------
# Integration: the default parameter set really compresses (real ffmpeg)
# ---------------------------------------------------------------------------


def _default_encode_args(src, output):
    """Exact default user settings mapped to ffmpeg args (as encoding.py does)."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-y",
        "-i",
        src,
        "-c:v",
        "libx265",
        "-preset",
        "medium",
        "-pix_fmt",
        "yuv420p",
        "-profile:v",
        "main",
        "-tag:v",
        "hvc1",
        "-map",
        "0:v?",
        "-map_chapters",
        "0",
        "-map_metadata",
        "0",
        "-crf",
        "28",
        "-sws_flags",
        "lanczos",
        "-vf",
        "scale=if(gt(iw\\,ih)\\,-2\\,min(iw\\,480)):if(gt(iw\\,ih)\\,min(ih\\,480)\\,-2):force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:a",
        "libopus",
        "-vbr",
        "on",
        "-b:a",
        "96k",
        "-ac",
        "2",
        "-map",
        "0:a?",
        "-movflags",
        "+faststart",
        output,
    ]


def test_default_parameters_actually_compress(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=30:duration=4",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "16",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(src),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    out = tmp_path / "out.mp4"
    subprocess.run(
        _default_encode_args(str(src), str(out)),
        check=True,
        capture_output=True,
        timeout=300,
    )

    src_size = src.stat().st_size
    out_size = out.stat().st_size
    assert out_size > 0
    # The whole point: the default set must shrink the file substantially
    assert out_size < src_size * 0.5, f"not compressed: src={src_size} out={out_size}"

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,profile,pix_fmt,width,height",
            "-of",
            "json",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    import json

    vinfo = json.loads(probe.stdout)["streams"][0]
    assert vinfo["codec_name"] == "hevc"
    # 8-bit main profile — the compatibility baseline (10-bit is opt-in)
    assert vinfo["profile"] == "Main"
    assert vinfo["pix_fmt"] == "yuv420p"
    # 480p: short side capped at 480 (1280x720 source → 854x480)
    assert min(vinfo["width"], vinfo["height"]) == 480

    aprobe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "json",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    ainfo = json.loads(aprobe.stdout)["streams"][0]
    assert ainfo["codec_name"] == "opus"


def test_h264_path_uses_high10_profile_when_10bit_enabled():
    # 10-bit H.264 must NOT use main profile (would fail); high10 instead
    src = _read_encoding_source()
    assert 'profile = "main10" if x265 else "high10"' in src
