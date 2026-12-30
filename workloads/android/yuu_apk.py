"""The only permitted sideload is this exact, publisher-signed split set."""

from __future__ import annotations

import hashlib
import http.client
import shutil
import ssl
import tempfile
import threading
import time
from pathlib import Path

# Public distribution cache, never a source of trust. Before pinning, verify
# every file with apksigner and the publisher's assetlinks.json. See runbook.
HOST = "pool.apk.aptoide.com"
STAGING = Path("/packages")
PREFIX = "/appupdater/com-yuurewards-app-1556-78102721-"
VERSION = 1556  # yuu HK & Macau 4.40.1, com.yuurewards.app
PARTS = (
    (
        "2e8ea30cf678559ba34f2f9b294eb489.apk",
        146957981,
        "76abcd0587c3ac76169a4219925dffc128d1e0a348f68459a2954e458fd662d1",
    ),
    (
        "8eab8736e4e990f30ef349587ae40f82-config-arm64-v8a.apk",
        29821678,
        "710e114f87189eddcedbe49084b954a9b216462ec178d95185c331f12d9321fb",
    ),
    (
        "2e549a0719e84bae674d9f48614d8635-config-mdpi.apk",
        1930394,
        "bba141c862576f1da879f4ed5b33939e23bcf130bc699270309223a8d5bde48f",
    ),
)


def clean_staging() -> None:
    # Each sidecar has its own disk-backed emptyDir. A container restart
    # keeps that volume, possibly with an abandoned 179 MB download.
    for path in STAGING.glob("yuu-*"):
        if not path.is_symlink() and path.is_dir():
            shutil.rmtree(path)


def fetch(directory: Path) -> tuple[Path, ...]:
    deadline = time.monotonic() + 180
    files = []
    for index, (suffix, length, digest) in enumerate(PARTS):
        conn = http.client.HTTPSConnection(
            HOST, timeout=15, context=ssl.create_default_context()
        )
        try:
            conn.request(
                "GET", PREFIX + suffix, headers={"Accept-Encoding": "identity"}
            )
            reply = conn.getresponse()
            if reply.status != 200 or reply.getheader("Content-Length") != str(length):
                raise OSError("Unexpected package response")
            path = directory / f"{index}.apk"
            with path.open("xb") as file:
                remaining = length
                while remaining:
                    chunk = reply.read1(min(262144, remaining))
                    if not chunk or time.monotonic() > deadline:
                        raise OSError("Package transfer interrupted")
                    file.write(chunk)
                    remaining -= len(chunk)
            verify(path, digest)
            files.append(path)
        finally:
            conn.close()
    return tuple(files)


def verify(path: Path, digest: str) -> None:
    hasher = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(262144), b""):
            hasher.update(chunk)
    if hasher.hexdigest() != digest:
        raise OSError("Invalid package digest")


class Download:
    """Only download off-lock. Installing always requires a fresh authorized call."""

    def __init__(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="yuu-", dir=STAGING)
        self.files: tuple[Path, ...] = ()
        self.worker = threading.Thread(target=self.stage, daemon=True)
        self.worker.start()

    def stage(self) -> None:
        try:
            self.files = fetch(Path(self.directory.name))
        except (OSError, http.client.HTTPException):
            # Empty files is a hard failure, reported to the requesting client.
            self.directory.cleanup()
