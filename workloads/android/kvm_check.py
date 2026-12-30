"""One disposable guest. No inbound service, credentials, taps or saved pixels."""

import math
import os
import resource
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

sys.path.insert(0, "/check")  # immutable ConfigMap, python -I -S
import boot
import control as phone
import viewer
import yuu_apk

START = time.monotonic()
HOME = Path("/home/androidusr")
TRANSIENT = (phone.Refused, subprocess.TimeoutExpired)


def report(*values: object) -> None:
    # Only numbers and locally defined categories. No SDK, UI or ADB output.
    print("check", round(time.monotonic() - START, 1), *values, flush=True)


def require(ok: object) -> None:
    if not ok:
        raise RuntimeError


def angle_settings() -> tuple[str, list[str]]:
    # Only the disposable AVD and its command line use ANGLE. Keep KVM and
    # guest Vulkan identical to the existing phone for this comparison.
    baseline = "hw.gpu.mode=swiftshader\n"
    require(boot.CONFIG.count(baseline) == 1)
    config = boot.CONFIG.replace(baseline, "hw.gpu.mode=swangle\n")
    args = boot.ARGS.copy()
    require(args[args.index("-accel") + 1] == "on")
    require(args[args.index("-feature") + 1] == "-Vulkan")
    i = args.index("-gpu") + 1
    require(args[i] == "swiftshader")
    args[i] = "swangle"
    return config, args


def verify_gles() -> None:
    # PackageManager can still list static Vulkan features on this Play image.
    require(not phone.adb("shell", "getprop", "ro.hardware.vulkan", timeout=8).strip())
    display = phone.adb("shell", "dumpsys", "SurfaceFlinger", timeout=15)
    require(
        any(
            line.lstrip().startswith(b"GLES:")
            and all(name in line for name in (b"ANGLE", b"SwiftShader", b"OpenGL ES"))
            for line in display.splitlines()
        )
    )
    report("ANGLE-GLES-ready")


def focus() -> str:
    try:
        package = phone.foreground().partition("/")[0]
    except phone.YuuNotResponding:
        return "anr"
    except TRANSIENT:
        return "transition"
    return {
        phone.YUU: "yuu",
        "com.google.android.apps.nexuslauncher": "home",
        "com.android.launcher3": "home",
        "com.google.android.permissioncontroller": "prompt",
        "com.android.permissioncontroller": "prompt",
    }.get(package, "other")


def wait_ready(proc: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 420
    booted = False
    adb_ready = False
    while time.monotonic() < deadline:
        require(proc.poll() is None)
        time.sleep(5)
        try:
            if not booted:
                status = phone.adb("shell", "getprop", "sys.boot_completed", timeout=4)
                adb_ready = True
                if status.strip() != b"1":
                    continue
                if not phone.installed(phone.STORE):
                    continue
                require(
                    phone.adb("shell", "getprop", "ro.build.version.release").strip()
                    == b"16"
                )
                report("Android16-Play-ready")
                booted = True
            load = float(phone.adb("shell", "cat", "/proc/loadavg").split()[0])
            if math.isfinite(load) and 0 <= load < 5 and focus() == "home":
                verify_gles()
                report("launcher-ready", load)
                return
        except TRANSIENT:
            continue
    if not adb_ready:
        # A fresh Play image can require interactive setup. This batch job
        # exposes no console, cannot grant permissions and must stop here.
        report("adb-setup-unavailable")
    else:
        report("launcher-timeout" if booted else "play-boot-timeout")
    raise TimeoutError


def launch(proc: subprocess.Popen[bytes], mode: str) -> float:
    require(proc.poll() is None and focus() == "home")
    report(mode, "launch")
    confirmed = None
    try:
        ack = phone.launch("yuu")
        if ack["foreground"] == phone.YUU:
            confirmed = time.monotonic()
        report(mode, "ack", confirmed is not None)
    except TRANSIENT:
        report(mode, "no-ack")
    # Never repeat a launch after an ambiguous response.
    stable = 0
    for _ in range(6):
        time.sleep(8)
        require(proc.poll() is None)
        state = focus()
        report(mode, "foreground", state)
        require(state != "anr")
        stable = stable + 1 if state == "yuu" else 0
        if not stable:
            confirmed = None
        elif confirmed is None:
            confirmed = time.monotonic()
    if confirmed is None or stable < 3:
        report(mode, "prompt-blocked" if state == "prompt" else "unstable")
        exits = phone.phone_health()["yuu_recent_exits"]
        report(mode, "last-exit", exits[0] if exits else "unavailable")
        raise RuntimeError
    if state == "yuu":
        try:
            nodes = phone.ui()
            labels = (
                "welcome",
                "log in",
                "join now",
                "sign in",
                "歡迎",
                "登入",
                "註冊",
            )
            welcome = any(
                word in node[field].lower()
                for node in nodes
                if node["package"] == phone.YUU
                for field in ("text", "content-desc")
                for word in labels
            )
            report(mode, "welcome", welcome, "nodes", len(nodes))
        except TRANSIENT:
            report(mode, "ui-unavailable")
    require(proc.poll() is None and focus() == "yuu")
    return confirmed


class Frames:
    def __init__(self) -> None:
        self.first = threading.Event()
        self.started = threading.Event()
        self.count = 0
        self.last_started = 0.0
        self.clean_eof = False
        self.ended = 0.0

    def drain(self, pipe: BinaryIO) -> None:
        while True:
            # A frame already in progress when focus changes cannot count.
            started = time.monotonic()
            prefix = pipe.read(1)
            if not prefix:
                self.ended = time.monotonic()
                self.clean_eof = True
                return
            self.started.set()
            header = prefix + pipe.read(len(viewer.HEADER) - 1)
            if header != viewer.HEADER or len(pipe.read(viewer.FRAME)) != viewer.FRAME:
                return
            self.count += 1
            self.last_started = started
            self.first.set()


def verify_stream(
    focused: float,
    last_started: float,
    code: int,
    elapsed: float,
    *,
    clean_eof: bool,
    reconnect: bool = True,
) -> None:
    require(code == viewer.CAPTURE_EXPIRED and elapsed >= viewer.CAPTURE_SECONDS)
    require(clean_eof)
    report("capture-expired")
    if last_started <= focused:
        if not reconnect:
            # A static screen can leave a single header read spanning the
            # transition. Defer the proof to the mandatory fresh capture.
            report("frame-timing-unconfirmed")
            return
        report("no-frame-after-focus")
        raise RuntimeError
    report("frame-after-focus")


class NoOutput(Exception):
    """A running screenrecord has not emitted a single byte before launch."""


def capture_session(proc: subprocess.Popen[bytes], *, reconnect: bool) -> None:
    # Drain the exact Android producer used by the private viewer. Count
    # complete frames locally without networking, retaining or logging them.
    frames = Frames()
    if reconnect:
        require(proc.poll() is None and focus() == "yuu")
        confirmed = time.monotonic()
        report("reconnect")
    started = time.monotonic()
    command = [
        phone.ADB,
        "-H",
        "127.0.0.1",
        "-P",
        "5037",
        "-s",
        "emulator-5554",
        "shell",
        "-T",
        viewer.CAPTURE_COMMAND,
    ]
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    ) as capture:
        pipe = capture.stdout
        if pipe is None:
            raise RuntimeError

        reader = threading.Thread(target=frames.drain, args=(pipe,), daemon=True)
        reader.start()
        silent = False
        try:
            if not frames.first.wait(viewer.FIRST_FRAME_TIMEOUT):
                report(
                    "first-frame-timeout", frames.started.is_set(), reader.is_alive()
                )
                require(capture.poll() is None and reader.is_alive())
                if not frames.started.is_set():
                    # Only this pre-launch case can enter the fallback.
                    silent = True
                    raise NoOutput
                require(frames.first.wait(9))
            require(capture.poll() is None)
            report("capture-ready", frames.count)
            if not reconnect:
                confirmed = launch(proc, "stream")
            # Only a final Android timeout exit and a fully drained pipe
            # constitute a clean end. Never certify a running process.
            remaining = started + viewer.CAPTURE_SECONDS + 12 - time.monotonic()
            code = capture.wait(timeout=max(1, remaining))
        finally:
            if capture.poll() is None:
                capture.terminate()
                try:
                    capture.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    capture.kill()
                    capture.wait(timeout=4)
            reader.join(4)
            report("frames", frames.count)
            require(not reader.is_alive())
            if silent:
                # The reader may have been descheduled with bytes queued
                # in the pipe. Only drained, empty output permits snapshots.
                require(frames.clean_eof and not frames.started.is_set())
        # A later reconnect cannot prove the first capture overlapped yuu.
        require(confirmed < frames.ended)
        verify_stream(
            confirmed,
            frames.last_started,
            code,
            frames.ended - started,
            clean_eof=frames.clean_eof,
            reconnect=reconnect,
        )
        require(proc.poll() is None and focus() == "yuu")


def snapshot_session(proc: subprocess.Popen[bytes], *, reconnect: bool) -> None:
    # Match the viewer's normal screencap fallback. Validate and discard
    # each frame in memory. Never report success as a screenrecord stream.
    def frame() -> None:
        require(proc.poll() is None)
        raw = phone.adb("shell", "-T", "screencap", timeout=30)
        require(len(viewer.display_rgb(bytearray(raw))) == viewer.FRAME)

    report("using-snapshots")
    frame()
    start = time.monotonic()
    count = 1
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = None if reconnect else pool.submit(launch, proc, "stream")
        while pending and not pending.done():
            require(time.monotonic() - start < viewer.CAPTURE_SECONDS)
            frame()
            count += 1
            time.sleep(0.25)
        if pending:
            pending.result()
    require(focus() == "yuu")
    frame()
    require(focus() == "yuu" and time.monotonic() - start < viewer.CAPTURE_SECONDS)
    report("snapshot-frames", count + 1)
    report("snapshot-after-focus")


def wakefulness() -> str:
    power = phone.adb("shell", "dumpsys", "power", timeout=8)
    for state in (b"Awake", b"Asleep", b"Dozing", b"Dreaming"):
        if b"mWakefulness=" + state in power or b"mWakefulnessRaw=" + state in power:
            return state.decode("ascii")
    return "unknown"


def streaming_launch(proc: subprocess.Popen[bytes]) -> None:
    # Both connect and reconnect wake the display in the private viewer.
    # Use a fresh producer after confirmed focus. Never replay a launch.
    for reconnect in (False, True):
        require(proc.poll() is None)
        report("before-wake", wakefulness())
        phone.gesture("wake", [])
        report("after-wake", wakefulness())
        try:
            capture_session(proc, reconnect=reconnect)
        except NoOutput:
            snapshot_session(proc, reconnect=reconnect)


def exercise(proc: subprocess.Popen[bytes], packages: tuple[Path, ...]) -> None:
    wait_ready(proc)
    require(not phone.installed(phone.YUU))
    result = phone.adb("install-multiple", *map(str, packages), timeout=150)
    require(b"Success" in result and phone.installed(phone.YUU))
    report("installed", yuu_apk.VERSION)
    launch(proc, "direct")
    # This package was just installed on a new, empty guest. No login, SMS,
    # account interaction, permission grants, or production volume.
    phone.adb("shell", "am", "force-stop", phone.YUU)
    wait_ready(proc)
    streaming_launch(proc)
    require(proc.poll() is None)


def shutdown(proc: subprocess.Popen[bytes]) -> None:
    status = proc.poll()
    report("emulator-before-cleanup", status)
    require(status is None)
    proc.terminate()
    try:
        code = proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=4)
        raise
    report("shutdown-status", code)
    require(code in (0, -signal.SIGTERM))


def main() -> None:
    boot.drop_privileges()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    require(Path.home() == HOME and not any(HOME.iterdir()))
    os.chdir(HOME)
    _, args = angle_settings()
    with tempfile.TemporaryDirectory() as work:
        report("fetching-pinned-splits")
        packages = yuu_apk.fetch(Path(work))
        # The SDK's key generator and ADB daemon inherit their parent's
        # file descriptors. Run preparation in a separate, quiet process.
        subprocess.run(
            [sys.executable, "-I", "-S", "/check/kvm_check.py", "prepare"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=60,
        )
        report("starting-KVM")
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                exercise(proc, packages)
            finally:
                shutdown(proc)
    report("both-launches-completed")


if __name__ == "__main__":
    # No exception bodies or SDK output may be forwarded to the cluster.
    sys.excepthook = lambda kind, _exc, _trace: report("failed", kind.__name__)
    if sys.argv[1:] == ["prepare"]:
        require(os.getuid() == 1300 and Path.home() == HOME and not any(HOME.iterdir()))
        boot.CONFIG, _ = angle_settings()
        require(boot.prepare(HOME) is None)
    else:
        require(len(sys.argv) == 1)
        main()
