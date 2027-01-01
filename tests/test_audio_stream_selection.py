"""Audio stream selection must skip tracks ffmpeg cannot decode.

CI run 38357639426 lost two encodes to
``[aist#0:2/none] Decoding requested, but no decoder found for: none`` ->
``[aost#0:2/libopus] Error initializing a simple filtergraph`` ->
``Error opening output files: Invalid argument``: ``-map 0:a?`` mapped a
QuickTime ``apac`` track that ffmpeg has no decoder for, so transcoding the
whole file aborted and no output was written.

The ``apac`` fixtures come from the shared ``media`` fixture in conftest.py,
which builds real containers with ffmpeg — a mock would never exercise the
decoder path that failed.
"""

import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _audio_indices(path):
    from VideoEncoder.utils.encoding import get_decodable_audio_indices

    return get_decodable_audio_indices(str(path))


def _audio_opts(**overrides):
    from VideoEncoder.utils.encoding import _audio_opts

    kwargs = {
        "audio_present": True,
        "a": "opus",
        "sample": "-ar 48000",
        "bitrate": "96",
        "audio_map": None,
        "channels_setting": "2.0",
        "audio_indices": [1],
    }
    kwargs.update(overrides)
    return _audio_opts(**kwargs)


def _encode_like_bot(media, src, out):
    """Run the real option builders against ffmpeg, as encode() does."""
    from VideoEncoder.utils import encoding

    codec, tunevideo, cabac, reframe, profile, crf, frame, aspect, preset = encoding._video_codec_opts(
        x265=False, tune="film", cbb=True, rf="4", bits=False, crf=30, fr="30", ap=False, preset="ultrafast"
    )
    indices = _audio_indices(src)
    audio_opts, channels = _audio_opts(
        audio_present=bool(indices),
        audio_indices=indices,
        audio_map=None,
    )
    progress = f"{out}.progress"
    open(progress, "w").close()
    parts = {
        "codec": codec,
        "tunevideo": tunevideo,
        "cabac": cabac,
        "reframe": reframe,
        "profile": profile,
        "crf": crf,
        "frame": frame,
        "aspect": aspect,
        "preset": preset,
        "video_opts": encoding._video_map_opts(False, profile, cabac, reframe, "MP4"),
        "sws": "-sws_flags lanczos",
        "watermark": encoding._filter_opts(
            res="480", watermark_on=False, hardsub=False, subs_path="", motion=False, motion_opacity=None
        ),
        "metadata": "",
        "subtitles": "",
        "audio_opts": audio_opts,
        "channels": channels,
        "finish": "-threads 2",
        "faststart": "-movflags +faststart",
    }
    return subprocess.run(
        [*encoding._assemble_command(parts, progress, str(src)), str(out)],
        capture_output=True,
        timeout=600,
    )


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
class TestDecodableAudioDetection:
    def test_apac_only_file_has_no_decodable_audio(self, media):
        assert _audio_indices(media.apac_mov()) == []

    def test_mixed_file_keeps_only_the_decodable_track(self, media):
        """The AAC track survives; only the apac one is dropped."""
        assert _audio_indices(media.mixed_mov()) == [1]

    def test_normal_audio_is_kept(self, media):
        assert _audio_indices(media.normal_mp4()) == [1]

    def test_missing_file_yields_no_indices(self, tmp_path):
        assert _audio_indices(tmp_path / "does-not-exist.mov") == []

    def test_undecodable_set_covers_every_ffprobe_spelling(self):
        """Cover every spelling ffprobe uses for an undecodable track.

        ``-show_streams`` JSON omits codec_name for apac; the entry-only
        probe reports "unknown" (ffmpeg 6.x) or "none" (older builds).
        """
        from VideoEncoder.utils.encoding import UNDECODABLE_AUDIO_CODECS

        assert {"", "unknown", "none"} <= UNDECODABLE_AUDIO_CODECS


# ---------------------------------------------------------------------------
# Option building
# ---------------------------------------------------------------------------
class TestAudioOpts:
    def test_never_maps_all_audio_when_indices_known(self):
        """The blanket ``-map 0:a?`` is what pulled in the apac track."""
        opts, _ = _audio_opts(audio_indices=[1])
        assert "-map 0:a?" not in opts
        assert "-map 0:1" in opts

    def test_no_decodable_audio_means_no_audio_output(self):
        assert _audio_opts(audio_present=True, audio_indices=[]) == ("", "")

    def test_absent_audio_means_no_audio_output(self):
        assert _audio_opts(audio_present=False, audio_indices=None) == ("", "")

    def test_multiple_decodable_tracks_are_all_mapped(self):
        opts, _ = _audio_opts(audio_indices=[1, 3])
        assert "-map 0:1" in opts
        assert "-map 0:3" in opts

    def test_requested_tracks_drop_undecodable_ones(self):
        """`/af` selection asking for both tracks keeps only the AAC one."""
        opts, _ = _audio_opts(audio_indices=[1], audio_map=[1, 2])
        assert "-map 0:1" in opts
        assert "-map 0:2" not in opts
        assert "-disposition:a:0 default" in opts

    def test_requested_tracks_all_undecodable_falls_back(self):
        opts, _ = _audio_opts(audio_indices=[1], audio_map=[2])
        assert "-map 0:1" in opts
        assert "-disposition:a:0 default" in opts

    def test_transcode_adds_async_resample(self):
        """Non-monotonic PTS make libopus abort with "Queue input is backward in time"."""
        opts, _ = _audio_opts(a="opus", audio_indices=[1])
        assert "-af aresample=async=1:first_pts=0" in opts

    def test_stream_copy_does_not_add_filters(self):
        """Filters are invalid on a stream copy and ffmpeg rejects the command."""
        opts, channels = _audio_opts(a="copy", audio_indices=[1])
        assert "-c:a copy" in opts
        assert "-af" not in opts
        assert channels == ""

    def test_no_probe_result_keeps_blanket_map(self):
        """Callers without a probe result still get the historical mapping."""
        opts, _ = _audio_opts(audio_indices=None)
        assert "-map 0:a?" in opts


# ---------------------------------------------------------------------------
# Real encodes (the CI regression)
# ---------------------------------------------------------------------------
class TestEncodeWithUndecodableAudio:
    def test_apac_file_still_encodes(self, media, tmp_path):
        """The exact CI failure: before the fix ffmpeg exited 2 with no output."""
        out = tmp_path / "out.mp4"
        result = _encode_like_bot(media, media.apac_mov(), out)
        assert result.returncode == 0, result.stderr.decode()[-800:]
        assert out.exists()
        assert out.stat().st_size > 0
        assert media.probe_codecs(out, "v") == ["h264"]
        assert media.count_streams(out, "a") == 0

    def test_mixed_file_keeps_its_decodable_audio(self, media, tmp_path):
        out = tmp_path / "out.mp4"
        result = _encode_like_bot(media, media.mixed_mov(), out)
        assert result.returncode == 0, result.stderr.decode()[-800:]
        assert media.count_streams(out, "a") == 1
        assert media.probe_codecs(out, "a") == ["opus"]

    def test_healthy_file_encodes_audio(self, media, tmp_path):
        out = tmp_path / "out.mp4"
        result = _encode_like_bot(media, media.normal_mp4(), out)
        assert result.returncode == 0, result.stderr.decode()[-800:]
        assert media.probe_codecs(out, "a") == ["opus"]


# ---------------------------------------------------------------------------
# Failure reporting
# ---------------------------------------------------------------------------
class TestFailureReporting:
    def test_stderr_is_not_logged_as_error_on_success(self):
        """x265 prints its [info] banner on stderr even when it succeeds."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        source = inspect.getsource(encode)
        assert "if proc.returncode:" in source
        assert 'LOGGER.error(f"FFmpeg failed (rc=' in source

    def test_failure_tail_is_logged(self):
        """'Error opening output files' is at the end of stderr, not the start."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        assert "e_response[-1500:]" in inspect.getsource(encode)

    def test_non_zero_exit_fails_the_encode(self):
        """A non-zero ffmpeg exit must never be uploaded as a partial file."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        assert 'LOGGER.error(f"Encoding failed: ffmpeg exited with {proc.returncode}")' in inspect.getsource(encode)


class TestProgressEditThrottle:
    """Editing the progress line every 3s trips Telegram's EditMessage quota."""

    def _source(self):
        import inspect

        from VideoEncoder.utils.encoding import handle_progress

        return inspect.getsource(handle_progress)

    def test_uses_edit_interval(self):
        from VideoEncoder.utils.encoding import PROGRESS_EDIT_INTERVAL

        assert PROGRESS_EDIT_INTERVAL >= 5.0
        assert "PROGRESS_EDIT_INTERVAL" in self._source()

    def test_skips_unchanged_percentage(self):
        assert "pct == last_pct" in self._source()
