import asyncio
import ipaddress
import os
import socket
import time
from urllib.parse import urlparse

import httpx
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .. import LOGGER, allow_others, encode_dir, owner
from .database.access_db import db
from .display_progress import clear_url_progress, progress_for_url
from .encoding import encode, extract_subs, is_media_file_valid
from .extract import extract_archive
from .uploads import upload_worker

start_but = InlineKeyboardMarkup(
    [
        [
            InlineKeyboardButton("sᴛᴀᴛs", callback_data="stats"),
            InlineKeyboardButton("Settings", callback_data="OpenSettings"),
        ]
    ]
)


async def check_chat(message, *, owner_only=False):
    """Authorize User!

    Owner always passes. Other users pass only when ALLOW_OTHERS is on —
    unless ``owner_only`` (destructive commands like /clear must stay
    owner-only regardless of ALLOW_OTHERS).
    """
    user_id = message.from_user.id
    if user_id in owner:
        return True
    if not owner_only and allow_others:
        return True
    return None


MAX_DOWNLOAD_BYTES = 4 * 1024**3  # 4 GiB hard cap per URL download

# Shown to the user when a downloaded file fails the pre-encode media probe
# (e.g. truncated Telegram download missing the moov atom).
CORRUPT_FILE_MESSAGE = "⚠️ Downloaded file is corrupted/incomplete — encoding skipped."


class _PinnedIPTransport(httpx.AsyncHTTPTransport):
    """HTTP transport that connects to a pre-resolved IP address.

    The hostname is kept for the ``Host`` header and TLS SNI, so the
    connection literally cannot be redirected to a different IP by a
    second DNS lookup — closing the DNS-rebinding TOCTOU window.
    """

    def __init__(self, ip: str, host: str, **kwargs):
        self._pin_ip = ip
        self._pin_host = host
        super().__init__(**kwargs)

    async def handle_async_request(self, request):
        request.url = request.url.copy_with(host=self._pin_ip)
        request.headers["Host"] = self._pin_host
        request.extensions["sni_hostname"] = self._pin_host
        return await super().handle_async_request(request)


def _resolve_public_ip(host: str) -> str:
    """Resolve `host` and raise unless every A/AAAA record is a public address.

    Blocks SSRF: localhost, private ranges, link-local, reserved, multicast
    and unspecified addresses are all rejected — including DNS-rebinding
    and decimal/dotted-obfuscation attempts, since we resolve ourselves.
    """
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ValueError(f"Cannot resolve host: {host}") from e
    if not infos:
        raise ValueError(f"Cannot resolve host: {host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError(f"Blocked non-public address: {ip}")
    return infos[0][4][0]


async def handle_url(url, filepath, msg):
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise ValueError("URL has no host")
    start = time.time()
    downloaded = 0
    total = 0
    timeout = httpx.Timeout(connect=30, read=60, write=60, pool=30)
    current_url = url
    for _ in range(6):  # at most 5 redirects, each hop re-checked and pinned
        hop = urlparse(current_url)
        if hop.scheme.lower() not in ("http", "https") or not hop.hostname:
            raise ValueError("Redirect to unsupported URL")
        # Resolve once, then pin the connection to that exact public IP so a
        # second DNS lookup (DNS rebinding) cannot steer us to an internal IP.
        ip = await asyncio.to_thread(_resolve_public_ip, hop.hostname)
        transport = _PinnedIPTransport(ip, hop.hostname)
        async with (
            httpx.AsyncClient(transport=transport, follow_redirects=False, timeout=timeout) as client,
            client.stream("GET", current_url) as resp,
        ):
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location")
                if not location:
                    raise ValueError("Redirect without location header")
                current_url = str(location)
                continue
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0) or 0)
            with open(filepath, "wb") as f:
                async for chunk in resp.aiter_bytes(1024 * 1024):
                    downloaded += len(chunk)
                    if downloaded > MAX_DOWNLOAD_BYTES:
                        raise ValueError("Download exceeds 4 GiB limit")
                    f.write(chunk)
                    await progress_for_url(downloaded, total, start, msg)
            break
    else:
        # Loop exhausted on redirects without ever receiving a body
        raise ValueError("Too many redirects")
    if total and downloaded < total:
        raise ValueError(f"Incomplete download: {downloaded}/{total} bytes")
    clear_url_progress(msg)


async def handle_encode(filepath, message, msg, audio_map=None):
    # Reject truncated/corrupted downloads before spending CPU on ffmpeg:
    # a half-written file (e.g. Telegram download interrupted mid-transfer)
    # probes fine by size but has no readable container (missing moov atom),
    # and would otherwise produce a 0-byte output and a confusing failure.
    if not await asyncio.to_thread(is_media_file_valid, filepath):
        LOGGER.error(f"Invalid media file, skipping encode: {filepath}")
        try:
            os.remove(filepath)
        except OSError:
            pass
        try:
            await msg.edit(CORRUPT_FILE_MESSAGE)
        except Exception:
            pass
        return None
    if await db.get_hardsub(message.from_user.id):
        subs = await extract_subs(filepath, msg)
        if not subs:
            await msg.edit("Something went wrong while extracting the subtitles!")
            return None
    new_file = await encode(filepath, message, msg, audio_map=audio_map)
    if new_file:
        await msg.edit("<code>Video Encoded, getting metadata...</code>")
        try:
            link = await upload_worker(new_file, message, msg)
            await msg.edit(f"Video Encoded Successfully! Link: {link}")
        except Exception as e:
            await msg.edit(f"Error while uploading: {e}")
            link = None

        # Immediate cleanup after upload
        try:
            os.remove(new_file)
            os.remove(filepath)
        except Exception:
            pass

    else:
        await message.reply("<code>Something wents wrong while encoding your file.</code>")
        try:
            os.remove(filepath)
        except Exception:
            pass
        link = None

    return link


async def handle_extract(archieve):
    # extract in-place next to the archive, then drop the archive
    archieve = os.path.abspath(archieve)
    dest = os.path.dirname(archieve)
    await asyncio.to_thread(extract_archive, archieve, dest)
    os.remove(archieve)
    return dest


EXTENSION_MAP = {
    ".tar.bz2": ".tar.bz2",
    ".tar.gz": ".tar.gz",
    ".bz2": ".bz2",
    ".gz": ".gz",
    ".tar.xz": ".tar.xz",
    ".tar": ".tar",
    ".tbz2": ".tbz2",
    ".tgz": ".tgz",
    ".zip": ".zip",
    ".7z": ".7z",
    ".Z": ".Z",
    ".rar": ".rar",
    ".iso": ".iso",
    ".wim": ".wim",
    ".cab": ".cab",
    ".apm": ".apm",
    ".arj": ".arj",
    ".chm": ".chm",
    ".cpio": ".cpio",
    ".cramfs": ".cramfs",
    ".deb": ".deb",
    ".dmg": ".dmg",
    ".fat": ".fat",
    ".hfs": ".hfs",
    ".lzh": ".lzh",
    ".lzma": ".lzma",
    ".lzma2": ".lzma2",
    ".mbr": ".mbr",
    ".msi": ".msi",
    ".mslz": ".mslz",
    ".nsis": ".nsis",
    ".ntfs": ".ntfs",
    ".rpm": ".rpm",
    ".squashfs": ".squashfs",
    ".udf": ".udf",
    ".vhd": ".vhd",
    ".xar": ".xar",
}


async def get_zip_folder(orig_path: str):
    for ext, strip in EXTENSION_MAP.items():
        if orig_path.endswith(ext):
            return orig_path.rsplit(strip, 1)[0]
    raise IndexError("File format not supported for extraction!")


def cleanup_task_files(filepath, task_uid):
    """Remove files owned by one finished task.

    Never touches other tasks' files (the old delete_downloads() wiped the
    whole shared download/encode dirs and could destroy a concurrent job's
    in-progress upload). The task's main input/output are already removed by
    handle_encode; this covers leftovers like extracted subtitle tracks.
    """
    leftovers = [filepath]
    if task_uid is not None:
        leftovers.append(os.path.join(encode_dir, f"{task_uid}.ass"))
    for p in leftovers:
        try:
            if p and os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass
