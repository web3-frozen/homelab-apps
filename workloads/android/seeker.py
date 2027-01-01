"""One USB endpoint for the dedicated test handset. Never expose ADB on the LAN."""

import base64
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ADB = "/opt/android/platform-tools/adb"
HOME = Path("/data/usb")
NODES = Path("/dev/bus/usb")
# ADB's listener parser recognises the literal "localhost" as loopback.
# A numeric host is valid for clients but rejected by the server's -L option.
SOCKET = "tcp:localhost:5037"
PRODUCT = ("0e8d", "201d")


def require(ok: object) -> None:
    if not ok:
        raise ValueError("unverified USB endpoint")


def environment() -> dict[str, str]:
    return {
        "HOME": str(HOME),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": "/tmp",
        # The kubelet allocated the only allowed node. Do not discover network
        # handsets or use adb keys supplied by the image or another container.
        "ADB_MDNS_AUTO_CONNECT": "0",
        "ADB_MDNS": "0",
        "ADB_LIBUSB": "0",
    }


def invoke(*args: str) -> bytes:
    return subprocess.run(
        [ADB, *args],
        env=environment(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=5,
    ).stdout.strip()


def private_folder(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid())
    path.chmod(0o700)


def identity() -> str:
    """Publish a validated pair together, never replace an existing identity."""
    private_folder(HOME)
    folder = HOME / ".android"
    if os.path.lexists(folder):
        private_folder(folder)
        if any(folder.iterdir()):
            return fingerprint(folder)
    # A terminated first attempt must never leave half a key pair in use.
    # This init container is the only writer on the dedicated RWO volume.
    with tempfile.TemporaryDirectory(dir=HOME, prefix=".pair-") as temp:
        stage = Path(temp) / "new"
        private_folder(stage)
        invoke("keygen", str(stage / "adbkey"))
        result = fingerprint(stage)
        stage.rename(folder)
        return result


def fingerprint(folder: Path) -> str:
    key = folder / "adbkey"
    public = folder / "adbkey.pub"
    for file in (key, public):
        info = file.lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and 0 < info.st_size < 8192
        )
        file.chmod(0o600)
    # Match the AOSP AdbDebuggingManager confirmation dialog. This legacy
    # fingerprint is for comparison on the device, never an authorization check.
    encoded = invoke("pubkey", str(key)).split()[0]
    require(encoded == public.read_bytes().split()[0])
    blob = base64.b64decode(encoded, validate=True)
    require(len(blob) == 524)
    return hashlib.md5(blob, usedforsecurity=False).digest().hex(":").upper()


def check_usb() -> None:
    nodes = list(NODES.glob("*/*"))
    require(len(nodes) == 1)
    node = nodes[0]
    info = node.lstat()
    require(stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == 189)
    require(re.fullmatch(r"[0-9]{3}/[0-9]{3}", str(node.relative_to(NODES))))
    bus, number = int(node.parent.name), int(node.name)
    require(bus > 0 and 1 <= number <= 127)
    require(os.minor(info.st_rdev) == (bus - 1) * 128 + number - 1)
    require(os.access(node, os.R_OK | os.W_OK))
    # Resolve the current kernel device too. A recycled bus address must not
    # silently select a different product after disconnection.
    path = Path("/sys/dev/char") / f"189:{os.minor(info.st_rdev)}"
    check_descriptors(path)


def check_descriptors(path: Path) -> None:
    require(
        tuple((path / f).read_text().strip() for f in ("idVendor", "idProduct"))
        == PRODUCT
    )
    require((path / "product").read_text().strip().casefold() == "seeker")
    interfaces = {
        tuple(
            int((part / attr).read_text().strip(), 16)
            for attr in ("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol")
        )
        for part in path.glob("*:*")
    }
    require((255, 66, 1) in interfaces and interfaces <= {(255, 66, 1), (6, 1, 1)})


def ready() -> None:
    check_usb()
    args = ("-H", "127.0.0.1", "-P", "5037", "-d")
    require(invoke(*args, "get-state") == b"device")
    require(invoke(*args, "shell", "getprop", "ro.product.model") == b"Seeker")
    require(invoke(*args, "shell", "getprop", "sys.boot_completed") == b"1")


def main(action: str) -> None:
    os.umask(0o077)
    if action == "identity":
        # The operator reads only this public fingerprint from the terminated
        # init container. Neither ADB output nor a key goes to the pod log.
        Path("/dev/termination-log").write_text("ADB fingerprint " + identity())
    elif action == "ready":
        ready()
    elif action == "serve":
        check_usb()
        require((HOME / ".android/adbkey").is_file())
        # Keep server output (including device serials) out of cluster logs.
        with open(os.devnull, "r+b", buffering=0) as null:
            for fd in (0, 1, 2):
                os.dup2(null.fileno(), fd)
        os.execve(ADB, [ADB, "-L", SOCKET, "server", "nodaemon"], environment())
    else:
        raise ValueError("mode")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        sys.exit("Seeker USB endpoint not ready")
