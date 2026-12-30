"""Prepare Google's pinned Play system image on a dedicated SDK cache volume."""

import hashlib
import http.client
import shutil
import ssl
import stat
import time
import zipfile
from pathlib import Path

ROOT = Path("/images")
HOST = "dl.google.com"
ARCHIVE = "/android/repository/sys-img/google_apis_playstore/x86_64-36.1_r04.zip"
SIZE = 2_001_299_692
SHA256 = "acdfbae7ed778026b9527a87b1813b481360c6050cab3d2f1c1e3ce9e9fdf420"
REQUIRED = (
    "system.img",
    "vendor.img",
    "kernel-ranchu",
    "ramdisk.img",
    "source.properties",
)


def fetch(path: Path) -> None:
    deadline = time.monotonic() + 900
    context = ssl.create_default_context()
    with path.open("xb") as target:
        # A dropped connection should not discard a nearly complete 2 GB
        # transfer. Only append an exact continuation. Verify the whole ZIP
        # against the pinned digest before interpreting any of its contents.
        for attempt in range(6):
            if time.monotonic() >= deadline:
                break
            start = target.tell()
            headers = {"Accept-Encoding": "identity"}
            if start:
                headers["Range"] = f"bytes={start}-"
            conn = http.client.HTTPSConnection(HOST, timeout=45, context=context)
            try:
                conn.request("GET", ARCHIVE, headers=headers)
                reply = conn.getresponse()
                if (
                    reply.status != (206 if start else 200)
                    or reply.getheader("Content-Length") != str(SIZE - start)
                    or reply.getheader("Content-Range")
                    != (f"bytes {start}-{SIZE - 1}/{SIZE}" if start else None)
                ):
                    raise ValueError("Unexpected Google Play system image response")
                while target.tell() < SIZE and time.monotonic() < deadline:
                    data = reply.read1(min(1024 * 1024, SIZE - target.tell()))
                    if not data:
                        raise ConnectionError("Interrupted Google Play image transfer")
                    target.write(data)
                if target.tell() == SIZE:
                    return
            except (ConnectionError, TimeoutError, http.client.IncompleteRead):
                if attempt == 5:
                    raise
            finally:
                conn.close()
    raise TimeoutError("Google Play system image download timed out")


def unpack(archive: Path, destination: Path) -> None:
    hasher = hashlib.sha256()
    with archive.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            hasher.update(chunk)
    if archive.stat().st_size != SIZE or hasher.hexdigest() != SHA256:
        raise ValueError("Google Play system image checksum mismatch")
    with zipfile.ZipFile(archive) as image:
        for entry in image.infolist():
            path = Path(entry.filename)
            if (
                path.parts[:1] != ("x86_64",)
                or ".." in path.parts
                or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise ValueError("Unexpected SDK archive entry")
            image.extract(entry, destination)
    if not all((destination / "x86_64" / name).is_file() for name in REQUIRED):
        raise ValueError("Incomplete SDK archive")


def prepare() -> None:
    # This init container is the sole writer. Publish the entire directory
    # atomically and mount only its x86_64 subdirectory, read-only, at runtime.
    final = ROOT / SHA256
    if final.exists():
        if not all((final / "x86_64" / name).is_file() for name in REQUIRED):
            raise ValueError("Incomplete cached SDK image")
        return
    partial = ROOT / "pending"
    if partial.is_dir():
        shutil.rmtree(partial)
    partial.mkdir(mode=0o700)
    archive = partial / "sdk.zip"
    fetch(archive)
    unpack(archive, partial)
    archive.unlink()
    partial.rename(final)


if __name__ == "__main__":
    prepare()
