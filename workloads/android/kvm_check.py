"""One disposable KVM guest. No inbound service, credentials, UI input or saved pixels."""

import math
import os
import resource
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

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
    while time.monotonic() < deadline:
        require(proc.poll() is None)
        time.sleep(5)
        try:
            if not booted:
                if (
                    phone.adb(
                        "shell", "getprop", "sys.boot_completed", timeout=4
                    ).strip()
                    != b"1"
                ):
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
                report("launcher-ready", load)
                return
        except TRANSIENT:
            continue
    raise TimeoutError


def launch(proc: subprocess.Popen[bytes], mode: str) -> None:
    require(proc.poll() is None and focus() == "home")
    report(mode, "launch")
    try:
        ack = phone.launch("yuu")
        report(mode, "ack", ack["foreground"] == phone.YUU)
    except TRANSIENT:
        report(mode, "no-ack")
    # Never repeat a launch after an ambiguous response.
    stable = 0
    for _ in range(6):
        time.sleep(8)
        require(proc.poll() is None)
        state = focus()
        report(mode, "foreground", state)
        require(state in {"yuu", "transition", "prompt"})
        stable = stable + 1 if state in {"yuu", "prompt"} else 0
    require(stable >= 3)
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


def streaming_launch(proc: subprocess.Popen[bytes]) -> None:
    # Drain the exact Android producer used by the private viewer. Count
    # complete frames locally without networking, retaining or logging them.
    first = threading.Event()
    frames = 0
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

        def drain() -> None:
            nonlocal frames
            while pipe.read(len(viewer.HEADER)) == viewer.HEADER:
                if len(pipe.read(viewer.FRAME)) != viewer.FRAME:
                    return
                frames += 1
                first.set()

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            require(first.wait(15) and capture.poll() is None)
            report("capture-ready", frames)
            before = frames
            launch(proc, "stream")
            require(frames > before and reader.is_alive() and capture.poll() is None)
        finally:
            if capture.poll() is None:
                capture.terminate()
                try:
                    capture.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    capture.kill()
                    capture.wait(timeout=4)
            reader.join(4)
            report("frames", frames)
            require(not reader.is_alive())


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
    report("both-launches-completed")


def main() -> None:
    boot.drop_privileges()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    require(Path.home() == HOME and not any(HOME.iterdir()))
    os.chdir(HOME)
    with tempfile.TemporaryDirectory() as work:
        report("fetching-pinned-splits")
        packages = yuu_apk.fetch(Path(work))
        require(boot.prepare(HOME) is None)
        report("starting-KVM")
        with subprocess.Popen(
            boot.ARGS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                exercise(proc, packages)
            finally:
                report("emulator-before-cleanup", proc.poll())
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=4)


if __name__ == "__main__":
    # No exception bodies or SDK output may be forwarded to the cluster.
    sys.excepthook = lambda kind, _exc, _trace: report("failed", kind.__name__)
    main()
