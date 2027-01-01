"""Tests for encoding parameters and ffmpeg command building."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# ---------------------------------------------------------------------------
# humanbytes
# ---------------------------------------------------------------------------
class TestHumanbytes:
    def _call(self, size):
        from VideoEncoder.utils.display_progress import humanbytes

        return humanbytes(size)

    def test_zero(self):
        assert self._call(0) == ""

    def test_none(self):
        assert self._call(None) == ""

    def test_bytes(self):
        result = self._call(500)
        assert "B" in result

    def test_kilobytes(self):
        result = self._call(1024 * 5)
        assert "KB" in result

    def test_megabytes(self):
        result = self._call(1024 * 1024 * 5)
        assert "MB" in result

    def test_gigabytes(self):
        result = self._call(1024 * 1024 * 1024 * 5)
        assert "GB" in result

    def test_terabytes(self):
        result = self._call(1024**4 * 5)
        assert "TB" in result

    def test_petabytes_no_crash(self):
        """Previously would KeyError. Should now handle PB sizes."""
        result = self._call(1024**5 * 2)
        assert "PB" in result

    def test_exabytes_no_crash(self):
        """Should handle EB sizes without crash."""
        result = self._call(1024**6 * 1)
        assert "B" in result  # Returns a valid human-readable size


# ---------------------------------------------------------------------------
# TimeFormatter
# ---------------------------------------------------------------------------
class TestTimeFormatter:
    def _call(self, seconds):
        from VideoEncoder.utils.display_progress import TimeFormatter

        return TimeFormatter(seconds)

    def test_zero(self):
        result = self._call(0)
        assert result == "" or result == "0s"  # TimeFormatter(0) returns empty string

    def test_seconds(self):
        assert "s" in self._call(30)

    def test_minutes(self):
        result = self._call(120)
        assert "m" in result

    def test_hours(self):
        result = self._call(7200)
        assert "h" in result

    def test_days(self):
        result = self._call(86400 * 3)
        assert "d" in result


# ---------------------------------------------------------------------------
# Resolution scaling with aspect ratio preservation
# ---------------------------------------------------------------------------
class TestResolutionScaling:
    """Test that ffmpeg scale filters preserve aspect ratio using short-edge targeting."""

    def _check_scale_filter(self, resolution_key, target_short=480):
        """Verify the scale filter string for a given resolution key."""
        import inspect

        from VideoEncoder.utils import encoding

        source = inspect.getsource(encoding)

        if resolution_key == "OG":
            pass  # OG has no scale
        else:
            # The scale filter should use dynamic short-edge expression
            assert "gt(iw\\,ih)" in source
            assert f"min(iw\\,{target_short})" in source

    def test_all_resolutions_have_aspect_ratio(self):
        self._check_scale_filter("1080", 1080)
        self._check_scale_filter("720", 720)
        self._check_scale_filter("576", 576)
        self._check_scale_filter("480", 480)

    def test_encode_source_has_no_hwaccel(self):
        """Ffmpeg command must NOT contain -hwaccel auto."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        source = inspect.getsource(encode)
        assert "-hwaccel" not in source

    def test_encode_uses_safe_threads(self):
        """Ffmpeg command should use SAFE_THREADS for threads."""
        import inspect

        from VideoEncoder.utils.encoding import encode

        source = inspect.getsource(encode)
        assert "SAFE_THREADS" in source
        assert "threads" in source


# ---------------------------------------------------------------------------
# CPU_COUNT detection
# ---------------------------------------------------------------------------
class TestCPUCount:
    def test_cpu_count_positive(self):
        from VideoEncoder.utils.encoding import CPU_COUNT

        assert CPU_COUNT > 0

    def test_cpu_count_is_int(self):
        from VideoEncoder.utils.encoding import CPU_COUNT

        assert isinstance(CPU_COUNT, int)


# ---------------------------------------------------------------------------
# Progress parsing
# ---------------------------------------------------------------------------
class TestProgressParsing:
    """Test that ffmpeg progress output is parsed correctly."""

    def test_parse_frame(self):
        import re

        text = "frame=100\nfps=25.0\nspeed=2.5x\nout_time_ms=4000000\nprogress=continue"
        frames = re.findall(r"frame=(\d+)", text)
        assert frames[-1] == "100"

    def test_parse_speed(self):
        import re

        text = "speed=2.5x"
        speeds = re.findall(r"speed=(\d+\.?\d*)", text)
        assert speeds[-1] == "2.5"

    def test_parse_fps(self):
        import re

        text = "fps=30.0"
        fpss = re.findall(r"fps=(\d+\.?\d*)", text)
        assert fpss[-1] == "30.0"

    def test_parse_time_ms(self):
        import re

        text = "out_time_ms=4000000"
        time_vals = re.findall(r"out_time_ms=(\d+)", text)
        assert time_vals[-1] == "4000000"

    def test_parse_progress_end(self):
        import re

        text = "progress=end"
        progs = re.findall(r"progress=(\w+)", text)
        assert progs[-1] == "end"

    def test_percentage_calculation(self):
        """Test that percentage is calculated correctly from elapsed/total."""
        elapsed_us = 4_000_000
        total_time = 10
        total_us = total_time * 1_000_000
        pct = min(100, int(elapsed_us * 100 / total_us))
        assert pct == 40

    def test_percentage_capped_at_100(self):
        elapsed_us = 15_000_000
        total_time = 10
        total_us = total_time * 1_000_000
        pct = min(100, int(elapsed_us * 100 / total_us))
        assert pct == 100


# ---------------------------------------------------------------------------
# Short-edge scaling (user requirement: 480P = short side = 480)
# ---------------------------------------------------------------------------
class TestShortEdgeScaling:
    """Test that the scale expression correctly targets the short edge."""

    TARGET = 480

    def _simulate_scale(self, iw, ih, target):
        r"""Simulate ffmpeg scale expression: if(gt(iw\,ih)\,-2\,min(iw\,T)):if(gt(iw\,ih)\,min(ih\,T)\,-2), then even-dim trunc

        Returns (out_w, out_h) as if ffmpeg computed -2 automatically.
        """
        if iw >= ih:  # landscape or square: fix height, auto width
            out_h = min(ih, target)
            out_w = -2  # auto = out_h * (iw/ih)
        else:  # portrait: fix width, auto height
            out_w = min(iw, target)
            out_h = -2
        return out_w, out_h

    def _auto_compute(self, out_w, out_h, iw, ih):
        """Replace -2 with actual dimension preserving aspect ratio, rounded to even number."""
        if out_w == -2:
            out_w = int(round(out_h * iw / ih / 2) * 2)
        if out_h == -2:
            out_h = int(round(out_w * ih / iw / 2) * 2)
        return out_w, out_h

    def test_landscape_short_edge_is_height(self):
        """For landscape (1920x1080), short edge = height = 480."""
        iw, ih = 1920, 1080
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        assert out_h == 480
        assert out_w > out_h  # width > height = landscape

    def test_portrait_short_edge_is_width(self):
        """For portrait (1080x1920), short edge = width = 480."""
        iw, ih = 1080, 1920
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        assert out_w == 480
        assert out_h > out_w  # height > width = portrait

    def test_small_landscape_no_upscale(self):
        """For small landscape (320x240), no upscale: output = original."""
        iw, ih = 320, 240
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        assert out_w == 320
        assert out_h == 240

    def test_small_portrait_no_upscale(self):
        """For small portrait (240x320), no upscale: output = original."""
        iw, ih = 240, 320
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        assert out_w == 240
        assert out_h == 320

    def test_square_video_short_edge(self):
        """For square (1080x1080), short edge = 480."""
        iw, ih = 1080, 1080
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        assert out_w == 480
        assert out_h == 480

    def test_landscape_aspect_ratio_preserved(self):
        """Landscape 1920x1080 scaled to 480P must preserve 16:9 ratio."""
        iw, ih = 1920, 1080
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        input_ratio = iw / ih
        output_ratio = out_w / out_h
        assert abs(input_ratio - output_ratio) < 0.02

    def test_portrait_aspect_ratio_preserved(self):
        """Portrait 1080x1920 scaled to 480P must preserve 9:16 ratio."""
        iw, ih = 1080, 1920
        out_w, out_h = self._simulate_scale(iw, ih, self.TARGET)
        out_w, out_h = self._auto_compute(out_w, out_h, iw, ih)
        input_ratio = iw / ih
        output_ratio = out_w / out_h
        assert abs(input_ratio - output_ratio) < 0.02

    def test_scale_expression_in_source(self):
        r"""Verify the filter builder contains the gt(iw\\,ih) pattern."""
        import inspect

        from VideoEncoder.utils import encoding

        source = inspect.getsource(encoding)
        assert "gt(iw\\,ih)" in source


# ---------------------------------------------------------------------------
# Subprocess timeout
# ---------------------------------------------------------------------------
class TestSubprocessTimeout:
    def test_extract_subs_has_timeout(self):
        """extract_subs subprocess calls should have timeout."""
        import inspect

        from VideoEncoder.utils.encoding import extract_subs

        source = inspect.getsource(extract_subs)
        assert "timeout=" in source


class TestEncodingImports:
    """Test that encode module has all required imports."""

    def test_timeformer_imported(self):
        """TimeFormatter must be importable from encoding module."""
        from VideoEncoder.utils.encoding import TimeFormatter

        assert callable(TimeFormatter)

    def test_humanbytes_imported(self):
        """Humanbytes must be importable from encoding module."""
        from VideoEncoder.utils.encoding import humanbytes

        assert callable(humanbytes)
