#!/usr/bin/env python3
"""Extract archives / disk images / installer formats.

Module form of the legacy `extract` helper. Callers use
`extract_archive(path, dest)` directly; `main()` keeps a CLI entry point.

Supports tar variants via Python's tarfile, common single-file compression
via zlib/bz2, and everything else via the `7z` binary if available.
"""

import bz2
import gzip
import os
import shutil
import subprocess
import sys
import tarfile

EXTRACT_TO_DIR = {
    ".zip": None,
    ".7z": None,
    ".rar": None,
    ".iso": None,
    ".wim": None,
    ".cab": None,
    ".apm": None,
    ".arj": None,
    ".chm": None,
    ".cpio": None,
    ".cramfs": None,
    ".deb": None,
    ".dmg": None,
    ".fat": None,
    ".hfs": None,
    ".lzh": None,
    ".lzma": None,
    ".lzma2": None,
    ".mbr": None,
    ".msi": None,
    ".mslz": None,
    ".nsis": None,
    ".ntfs": None,
    ".rpm": None,
    ".squashfs": None,
    ".udf": None,
    ".vhd": None,
    ".xar": None,
    ".tar.xz": None,
    ".tar.bz2": None,
    ".tar.gz": None,
    ".tar": None,
    ".tbz2": None,
    ".tgz": None,
}


MAX_EXTRACT_BYTES = 20 * 1024**3  # 20 GiB hard cap per archive (zip-bomb guard)


def _bounded_copy(fin, fout, limit=MAX_EXTRACT_BYTES):
    total = 0
    while True:
        chunk = fin.read(1024 * 1024)
        if not chunk:
            return
        total += len(chunk)
        if total > limit:
            raise RuntimeError("Archive expands beyond size limit")
        fout.write(chunk)


def _check_dest_size(dest):
    total = 0
    for dirpath, _, files in os.walk(dest):
        for f in files:
            total += os.path.getsize(os.path.join(dirpath, f))
            if total > MAX_EXTRACT_BYTES:
                shutil.rmtree(dest, ignore_errors=True)
                raise RuntimeError("Archive expands beyond size limit")


def extract_tar(path, dest):
    with tarfile.open(path) as tf:
        # filter="data" blocks path traversal and special files.
        # Python >=3.13 always has tarfile.data_filter.
        total = sum(m.size for m in tf.getmembers() if m.isreg())
        if total > MAX_EXTRACT_BYTES:
            raise RuntimeError("Archive expands beyond size limit")
        tf.extractall(dest, filter="data")
    _check_dest_size(dest)


def extract_seven_zip(path, dest):
    exe = shutil.which("7z") or shutil.which("7za") or shutil.which("7zr")
    if exe is None:
        raise RuntimeError("7z not found in PATH")
    # 7z has no byte-bounded streaming API; guard with a size check on the
    # archive itself plus a post-extract sweep (zip-bomb: an oversized
    # archive is already rejected before we spawn 7z).
    if os.path.getsize(path) > MAX_EXTRACT_BYTES:
        raise RuntimeError("Archive exceeds size limit")
    subprocess.run([exe, "x", "-y", path, f"-o{dest}"], check=True)
    _check_dest_size(dest)


def extract_archive(path, dest):
    """Extract `path` into `dest`. Raises on unsupported/failed archives."""
    base = os.path.basename(path)

    # tar variants (incl. .tar.xz/.tar.bz2/.tar.gz)
    for ext in (".tar.xz", ".tar.bz2", ".tar.gz", ".tar", ".tbz2", ".tgz"):
        if base.endswith(ext):
            extract_tar(path, dest)
            return

    # single-file compression
    if base.endswith(".gz") and not base.endswith(".tar.gz"):
        out = base[:-3]
        with gzip.open(path, "rb") as fin, open(os.path.join(dest, out), "wb") as fout:
            _bounded_copy(fin, fout)
        return
    if base.endswith(".bz2") and not base.endswith(".tar.bz2"):
        out = base[:-4]
        with bz2.open(path, "rb") as fin, open(os.path.join(dest, out), "wb") as fout:
            _bounded_copy(fin, fout)
        return

    # 7z-based formats
    for ext in EXTRACT_TO_DIR:
        if base.endswith(ext):
            extract_seven_zip(path, dest)
            return

    raise RuntimeError(f"'{path}' cannot be extracted")


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {os.path.basename(sys.argv[0])} FILES", file=sys.stderr)
        return 1

    path = sys.argv[1]
    if not os.path.isfile(path):
        print(f"'{path}' is not a file", file=sys.stderr)
        return 1

    dest = os.path.dirname(os.path.abspath(path))

    try:
        extract_archive(path, dest)
        return 0
    except Exception as e:
        print(f"extract failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
