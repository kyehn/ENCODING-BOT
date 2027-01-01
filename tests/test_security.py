"""Real security tests: SSRF guard, download size cap, path safety.

These call the actual production functions (VideoEncoder.utils.helper),
not self-fulfilling string comparisons.
"""

import pytest


class TestResolvePublicIP:
    """_resolve_public_ip must reject every non-public address."""

    def _resolve(self, host):
        from VideoEncoder.utils.helper import _resolve_public_ip

        return _resolve_public_ip(host)

    @pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "0.0.0.0"])
    def test_rejects_loopback(self, host):
        with pytest.raises(ValueError, match="Blocked"):
            self._resolve(host)

    @pytest.mark.parametrize("host", ["10.1.2.3", "192.168.1.1", "172.16.0.1"])
    def test_rejects_private_ranges(self, host):
        with pytest.raises(ValueError, match="Blocked"):
            self._resolve(host)

    @pytest.mark.parametrize("host", ["169.254.169.254", "224.0.0.1"])
    def test_rejects_linklocal_reserved(self, host):
        with pytest.raises(ValueError, match="Blocked"):
            self._resolve(host)

    def test_accepts_public_ip(self):
        assert self._resolve("8.8.8.8") == "8.8.8.8"

    def test_domain_resolving_to_private_is_blocked(self, monkeypatch):
        # DNS-rebinding style: a domain that resolves to 127.0.0.1
        import socket

        from VideoEncoder.utils.helper import _resolve_public_ip

        monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))])
        with pytest.raises(ValueError, match="Blocked"):
            _resolve_public_ip("evil.example.com")

    def test_unresolvable_host_raises(self):
        with pytest.raises(ValueError, match="Cannot resolve"):
            self._resolve("nonexistent.invalid")


class _FakeResp:
    """httpx response stand-in; all data comes via __init__ (class bodies
    cannot see closure variables).
    """

    def __init__(self, status=200, headers=None, body=b""):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = [body]

    def raise_for_status(self):
        # Not httpx.HTTPStatusError: tests/conftest mocks httpx, and raising
        # a MagicMock is impossible. RuntimeError carries the same intent.
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    async def aiter_bytes(self, _):
        for c in self._chunks:
            yield c


class _FakeClient:
    """httpx.AsyncClient stand-in returning a canned response."""

    def __init__(self, resp=None):
        self._resp = resp

    def stream(self, method, url):
        class _Stream:
            def __init__(self, resp):
                self._resp = resp

            async def __aenter__(self):
                return self._resp

            async def __aexit__(self, *a):
                return False

        return _Stream(self._resp)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class TestHandleURL:
    """handle_url must enforce scheme + size limits."""

    @staticmethod
    def _patch(monkeypatch, resp):
        from VideoEncoder.utils.helper import httpx as helper_httpx

        async def _noop(*a, **k):
            return None

        monkeypatch.setattr("VideoEncoder.utils.helper._resolve_public_ip", lambda h: "8.8.8.8")
        monkeypatch.setattr("VideoEncoder.utils.helper.progress_for_url", _noop)
        monkeypatch.setattr(helper_httpx, "AsyncClient", lambda *a, **k: _FakeClient(resp))

    @pytest.mark.asyncio
    async def test_rejects_file_scheme(self, monkeypatch, tmp_path):
        from VideoEncoder.utils.helper import handle_url

        with pytest.raises(ValueError, match="Unsupported URL scheme"):
            await handle_url("file:///etc/passwd", str(tmp_path / "x"), None)

    @pytest.mark.asyncio
    async def test_rejects_ftp_scheme(self, monkeypatch, tmp_path):
        from VideoEncoder.utils.helper import handle_url

        with pytest.raises(ValueError, match="Unsupported URL scheme"):
            await handle_url("ftp://evil.com/x", str(tmp_path / "x"), None)

    @pytest.mark.asyncio
    async def test_downloads_public_url(self, monkeypatch, tmp_path):
        import os

        from VideoEncoder.utils.helper import handle_url

        self._patch(monkeypatch, _FakeResp(status=200, body=b"x" * 1024))
        filepath = str(tmp_path / "out.bin")
        await handle_url("https://example.com/v.mp4", filepath, None)
        assert os.path.getsize(filepath) == 1024

    @pytest.mark.asyncio
    async def test_http_error_raises(self, monkeypatch, tmp_path):
        from VideoEncoder.utils.helper import handle_url

        self._patch(monkeypatch, _FakeResp(status=404))
        with pytest.raises(RuntimeError, match="HTTP 404"):
            await handle_url("https://example.com/missing", str(tmp_path / "x"), None)

    @pytest.mark.asyncio
    async def test_size_cap(self, monkeypatch, tmp_path):
        from VideoEncoder.utils.helper import MAX_DOWNLOAD_BYTES, handle_url

        self._patch(
            monkeypatch,
            _FakeResp(
                status=200,
                headers={"content-length": str(MAX_DOWNLOAD_BYTES + 1)},
                body=b"y" * (MAX_DOWNLOAD_BYTES + 1),
            ),
        )
        with pytest.raises(ValueError, match="4 GiB"):
            await handle_url("https://example.com/big.mp4", str(tmp_path / "x"), None)
