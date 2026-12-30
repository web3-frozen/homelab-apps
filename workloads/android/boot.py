"""Start a single, persistent, release-signed Play AVD. Never wipe user data."""

import fcntl
import json
import os
import re
import select
import signal
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

SDK = Path(os.environ["ANDROID_HOME"])
ADB = str(SDK / "platform-tools/adb")
EMULATOR = str(SDK / "emulator/emulator")
TARGET = "android-36.1"
IMAGE = f"system-images/{TARGET}/google_apis_playstore/x86_64"
SETUP = Path("/setup/phone.sock")
PENDING = Path.home() / ".android/initial-setup"
STARTUP_PID_LIMIT = 128
CONFIG = f"""AvdId=phone
avd.ini.displayname=Phone
PlayStore.enabled=true
abi.type=x86_64
hw.cpu.arch=x86_64
hw.cpu.ncore=2
hw.ramSize=2560
hw.device.name=pixel_6
hw.keyboard=yes
hw.lcd.width=720
hw.lcd.height=1280
hw.lcd.density=320
hw.gpu.enabled=yes
hw.gpu.mode=swiftshader
disk.dataPartition.size=6G
image.sysdir.1={IMAGE}/
tag.id=google_apis_playstore
tag.display=Google Play
"""
ARGS = [
    EMULATOR,
    "-avd",
    "phone",
    "-port",
    "5554",
    "-accel",
    "on",
    "-no-window",
    "-no-audio",
    "-no-snapshot",
    "-no-boot-anim",
    "-no-metrics",
    "-gpu",
    "swiftshader",
    # Keep SwiftShader GLES and KVM, but avoid the guest Vulkan path while
    # investigating emulator SIGSEGVs during yuu startup without capture.
    "-feature",
    "-Vulkan",
    "-camera-back",
    "none",
    "-camera-front",
    "none",
    "-timezone",
    "Asia/Hong_Kong",
]


def drop_privileges() -> None:
    # The Ubuntu kvm GID varies by node. Never chown or chmod the device.
    device = os.stat("/dev/kvm", follow_symlinks=False)
    if not stat.S_ISCHR(device.st_mode) or device.st_rdev != os.makedev(10, 232):
        sys.exit("Expected the allocated KVM character device")
    os.setgroups([device.st_gid] if device.st_gid else [])
    os.setgid(1301)
    os.setuid(1300)
    if os.getuid() != 1300 or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        sys.exit("Android user cannot open the allocated KVM device")


class Marker(NamedTuple):
    pid: int
    device: int
    inode: int
    changed_ns: int


def require_absent(pid: int) -> None:
    # Match the SDK's kill(pid, 0) check. Only ESRCH proves absence.
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    except PermissionError:
        sys.exit("Cannot verify SDK process owner")
    sys.exit("Android device is in use")


def avoid_pid_reuse(avd: Path, previous: Marker | None) -> None:
    # This container's PID 1 holds both writer locks. After an unclean
    # restart ADB, one of its threads, or the SDK may otherwise inherit
    # the stale marker's low ID and look like another running emulator.
    if previous is None or os.getpid() != 1 or previous.pid > STARTUP_PID_LIMIT:
        return
    require_absent(previous.pid)
    # Reap each short-lived child before starting the next. The SDK alone
    # decides whether to reclaim its marker. Never edit or remove it here.
    for _ in range(STARTUP_PID_LIMIT):
        child = subprocess.Popen(["/usr/bin/true"])
        if child.wait() != 0:
            sys.exit("Could not verify startup PID allocation")
        if child.pid >= previous.pid:
            break
    else:
        sys.exit("Unexpected startup PID allocation")
    require_absent(previous.pid)
    if read_marker(avd) != previous:
        sys.exit("SDK process marker changed before launch")


def prepare(home: Path) -> Marker | None:
    if not (SDK / IMAGE / "system.img").is_file():
        sys.exit("Missing API 36.1 Google Play image")
    android = home / ".android"
    phone = android / "avd/phone.avd"
    profile = phone.parent / "phone.ini"
    if phone.exists() and (
        not profile.is_file()
        or f"target={TARGET}" not in profile.read_text().splitlines()
    ):
        sys.exit("Refusing to reuse a different or unidentified Android profile")
    if not phone.exists():
        # A new phone may need USB debugging enabled through Android Settings.
        # Never open this path for an existing device or after provisioning.
        phone.parent.mkdir(parents=True, exist_ok=True)
        (android / "initial-setup").touch(mode=0o600)
        # Publish the target before the first AVD directory exists. A power
        # loss during creation must never leave an unidentified phone.
        staging = profile.with_suffix(".tmp")
        staging.write_text(f"avd.ini.encoding=UTF-8\npath={phone}\ntarget={TARGET}\n")
        staging.replace(profile)
        phone.mkdir()
    with instance_lock(phone) as previous:
        avoid_pid_reuse(phone, previous)
        # Only regenerate the device description, never its disks, keys or accounts.
        (phone / "config.ini").write_text(CONFIG)
        key = android / "adbkey"
        if not key.exists():
            subprocess.run([ADB, "keygen", str(key)], check=True, timeout=15)
        subprocess.run([ADB, "start-server"], check=True, timeout=15)
        return previous


def console(*args: str, deadline: float | None = None) -> bytes:
    # The SDK authenticates locally. Its console token never leaves this container.
    timeout = 5.0 if deadline is None else min(5.0, deadline - time.monotonic())
    if timeout <= 0:
        raise TimeoutError("Setup deadline expired")
    output = subprocess.check_output(
        [ADB, "-s", "emulator-5554", "emu", *args],
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )
    if not output.rstrip().endswith(b"OK"):
        raise ValueError("Console unavailable")
    return output


def setup_action(request: object, deadline: float) -> bytes:
    """Only physical display and touch on an unprovisioned, empty phone."""
    if not isinstance(request, list) or not request:
        raise ValueError("Expected a setup action")
    if request == ["screen"]:
        with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
            console("screenrecord", "screenshot", directory, deadline=deadline)
            (frame,) = Path(directory).glob("Screenshot_*.png")
            if frame.stat().st_size > 5_000_000:
                raise ValueError("Unexpected frame size")
            return frame.read_bytes()
    action, *coords = request
    bounds = [720, 1280] if action == "tap" else [720, 1280, 720, 1280, 3001]
    if (
        action not in ("tap", "swipe")
        or len(coords) != len(bounds)
        or any(
            type(n) is not int or not 0 <= n < bound for n, bound in zip(coords, bounds)
        )
    ):
        raise ValueError("Invalid setup touch")
    x, y = coords[:2]
    # Reserve time to lift the finger even if an intermediate command fails.
    motion_deadline = deadline - 2
    if motion_deadline <= time.monotonic():
        raise TimeoutError("Expired gesture")
    try:
        console("event", "mouse", str(x), str(y), "0", "1", deadline=motion_deadline)
        if action == "swipe":
            x0, y0, x1, y1, ms = coords
            for step in range(1, 13):
                time.sleep(ms / 12000)
                x = round(x0 + (x1 - x0) * step / 12)
                y = round(y0 + (y1 - y0) * step / 12)
                console(
                    "event", "mouse", str(x), str(y), "0", "1", deadline=motion_deadline
                )
    finally:
        console("event", "mouse", str(x), str(y), "0", "0", deadline=deadline)
    return b"ok"


class SetupHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(8)
        try:
            data = self.rfile.readline(129)
            if len(data) > 128 or not data.endswith(b"\n"):
                return
            envelope = json.loads(data)
            if (
                not isinstance(envelope, list)
                or len(envelope) != 2
                or type(envelope[0]) is not int
            ):
                return
            deadline = min(envelope[0] / 1000, time.monotonic() + 15)
            with SETUP.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not PENDING.is_file() or deadline <= time.monotonic():
                    return
                # The protocol accepts one request and waits for its response.
                # A disconnected sender or further bytes invalidate a queued touch.
                if select.select([self.request], [], [], 0)[0]:
                    return
                self.wfile.write(setup_action(envelope[1], deadline))
        except (ValueError, OSError, OverflowError, subprocess.SubprocessError):
            # EOF tells the bridge to fail this request. Never log the input.
            return


def serve_setup() -> None:
    SETUP.with_suffix(".lock").touch(mode=0o600)
    with socketserver.UnixStreamServer(str(SETUP), SetupHandler) as server:
        server.timeout = 1
        while PENDING.is_file():
            server.handle_request()
    SETUP.unlink(missing_ok=True)


def power_off() -> None:
    # Ask Android to flush and unmount userdata first. The console is available
    # even before the initial USB debugging step or if adbd has stopped.
    try:
        subprocess.run(
            [ADB, "-s", "emulator-5554", "shell", "svc", "power", "shutdown"],
            check=True,
            capture_output=True,
            timeout=40,
        )
    except subprocess.SubprocessError:
        print("Guest shutdown unavailable. Requesting emulator shutdown.", flush=True)
        console("kill")


def read_marker(avd: Path) -> Marker | None:
    """Read only the SDK's NUL-terminated Linux PID marker."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        marker = os.open(avd / "hardware-qemu.ini.lock", flags)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(marker)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            sys.exit("Invalid SDK process marker")
        value = os.read(marker, 12)
        if re.fullmatch(rb"[1-9][0-9]{0,9}\x00", value):
            return Marker(int(value[:-1]), info.st_dev, info.st_ino, info.st_ctime_ns)
        return None
    finally:
        os.close(marker)


@contextmanager
def instance_lock(avd: Path) -> Iterator[Marker | None]:
    """Exclude direct SDK writers during preparation, including first boot."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CREAT
    fd = os.open(avd / "multiinstance.lock", flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            sys.exit("Invalid SDK instance lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Android device is in use")
        yield read_marker(avd)
    finally:
        # The SDK takes this same kernel lock during normal startup.
        os.close(fd)


def start_phone(home: Path) -> None:
    # Keep one supervisor per PVC even between SDK processes. Acquire the
    # directory lock before rewriting the device description or starting ADB.
    directory = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Android device is in use")
        avd = home / ".android/avd/phone.avd"
        previous = prepare(home)
        run_emulator(avd, previous)
    finally:
        os.close(directory)


def run_emulator(avd: Path, previous: Marker | None) -> None:
    stopping = False
    active: subprocess.Popen[bytes] | None = None

    def terminate(*_: object) -> None:
        nonlocal stopping
        stopping = True
        if active is not None:
            # preStop can return just before the guest has finished powering off.
            try:
                active.wait(timeout=8)
            except subprocess.TimeoutExpired:
                active.terminate()

    signal.signal(signal.SIGTERM, terminate)
    SETUP.unlink(missing_ok=True)
    for attempt in range(2):
        if stopping:
            return
        conflict = booted = False
        with subprocess.Popen(
            ARGS, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        ) as proc:
            active = proc
            if stopping:
                proc.terminate()
            print("Starting the Google Play phone with KVM", flush=True)
            # Never log the SDK output. It includes the ADB identity.
            assert proc.stdout is not None
            for line in proc.stdout:
                if b"Boot completed in" in line:
                    booted = True
                    print(
                        "Android booted. Waiting for ADB and Google Play.", flush=True
                    )
                    if PENDING.is_file() and not SETUP.exists():
                        threading.Thread(target=serve_setup, daemon=True).start()
                elif (
                    b"FATAL" in line
                    and b"Running multiple emulators with the same AVD" in line
                ):
                    conflict = True
                    print("SDK reported an AVD instance conflict.", flush=True)
                elif any(level in line for level in (b"ERROR", b"PANIC", b"FATAL")):
                    # A hint for diagnosis, never the SDK line or a substring.
                    if re.search(
                        rb"gfxstream|swiftshader|vulkan|opengl|\bEGL|ColorBuffer|FrameBuffer",
                        line,
                        re.IGNORECASE,
                    ):
                        print("SDK graphics error.", flush=True)
                    elif re.search(rb"\badb\b", line, re.IGNORECASE):
                        print("SDK ADB error.", flush=True)
                    else:
                        print(
                            "SDK error. Check KVM, disk space and device readiness.",
                            flush=True,
                        )
            code = proc.wait()
            active = None
        if not code:
            return
        if code == -signal.SIGSEGV:
            sys.exit(f"Emulator stopped with status {code} (SIGSEGV)")
        # A new PID namespace can give this process the very PID recorded by
        # the previous worker. Once reaped, let the SDK reclaim its own marker
        # on one normal launch. Never remove lock files or skip SDK checks.
        if not (
            attempt == 0
            and code == 1
            and conflict
            and not booted
            and not stopping
            and previous is not None
            and previous.pid == proc.pid
        ):
            sys.exit(f"Emulator stopped with status {code}")
        with instance_lock(avd) as current:
            if current != previous:
                sys.exit("SDK process marker changed after launch")
            require_absent(previous.pid)
        print("SDK detected a recycled process ID. Retrying once.", flush=True)


def probe(live: bool) -> None:
    adb = [ADB, "-s", "emulator-5554"]
    boot = subprocess.run(
        [*adb, "shell", "getprop", "sys.boot_completed"],
        timeout=3,
        capture_output=True,
        check=False,
    )
    if boot.returncode or boot.stdout.strip() != b"1":
        if (
            PENDING.is_file()
            and SETUP.is_socket()
            and b"I am alive!" in console("ping")
        ):
            return
        sys.exit(1)
    if live:
        return
    store = subprocess.check_output(
        [*adb, "shell", "pm", "path", "com.android.vending"], timeout=3
    )
    if not store.startswith(b"package:"):
        sys.exit(1)
    if PENDING.is_file():
        # A readiness tick must not retire the socket during a touch. If busy,
        # the next tick can finish provisioning once the finger is up.
        with SETUP.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            PENDING.unlink(missing_ok=True)


def main() -> None:
    drop_privileges()
    os.umask(0o077)
    home = Path.home()
    os.chdir(home)
    if sys.argv[1:] in (["ready"], ["live"]):
        probe(sys.argv[1] == "live")
        return
    if sys.argv[1:] == ["stop"]:
        power_off()
        return
    if len(sys.argv) != 1:
        sys.exit("Unknown boot operation")
    start_phone(home)


if __name__ == "__main__":
    main()
