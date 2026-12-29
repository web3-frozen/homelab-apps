"""Private, single-device UI bridge. No remote shell, file access or APK upload."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import socket
import socketserver
import ssl
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

YUU = "com.yuurewards.app"
STORE = "com.android.vending"
ADB = "/opt/android/platform-tools/adb"
STATE = Path("/state")
TLS = Path("/tls")
CLIENT = Path("/control/client.crt")
SETUP = Path("/setup/phone.sock")
KEYS = {"home", "back", "enter", "wake", "delete"}


class Refused(Exception):
    """Only these fixed messages may be sent to a client."""


def adb(*args: str) -> bytes:
    # Explicit host and serial. Never log the arguments, output or UI.
    result = subprocess.run(
        [ADB, "-H", "127.0.0.1", "-P", "5037", "-s", "emulator-5554", *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
        timeout=45 if "uiautomator" in args or "-W" in args else 20,
    )
    if result.returncode:
        raise Refused("Device operation failed. Check boot and ADB readiness.")
    return result.stdout


def installed(package: str) -> bool:
    # pm path returns exit 1 for an absent package on some Android releases.
    output = adb("shell", "pm", "list", "packages", package)
    return f"package:{package}".encode() in output.splitlines()


def foreground() -> str:
    data = adb("shell", "dumpsys", "window", "displays")
    focus = re.search(rb"mCurrentFocus=Window\{[^\n]*? u\d+ ([\w.]+)/([\w.$]+)", data)
    if not focus:
        raise Refused("Cannot verify the foreground window.")
    return "/".join(group.decode("ascii") for group in focus.groups())


def hierarchy() -> ET.Element:
    # A PTY keeps the hierarchy off guest storage. Only return bounded fields.
    data = adb("shell", "-tt", "uiautomator", "dump", "/dev/tty")
    start = data.find(b"<hierarchy")
    end = data.rfind(b"</hierarchy>")
    if start < 0 or end < start or len(data) > 2_000_000 or b"<!" in data:
        raise Refused("Could not read the UI hierarchy.")
    root = ET.fromstring(data[start : end + len(b"</hierarchy>")])
    for node in root.iter("node"):
        if node.get("password") == "true":
            raise Refused("Password field visible. Use private mode.")
    return root


def ui() -> list[dict[str, str]]:
    elements: list[dict[str, str]] = []
    for node in hierarchy().iter("node"):
        if len(elements) < 150 and (
            node.get("text")
            or node.get("content-desc")
            or node.get("clickable") == "true"
        ):
            elements.append(
                {
                    field: node.get(field, "")[:160]
                    for field in (
                        "text",
                        "content-desc",
                        "package",
                        "resource-id",
                        "bounds",
                        "clickable",
                        "enabled",
                    )
                }
            )
    return elements


def launch(action: str) -> dict[str, str]:
    if action == "store":
        intent = [
            "-a",
            "android.intent.action.VIEW",
            "-d",
            f"market://details?id={YUU}",
            "-p",
            STORE,
        ]
    else:
        if not installed(YUU):
            raise Refused("Install yuu HK & Macau in Google Play first.")
        intent = [
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-p",
            YUU,
        ]
    result = adb("shell", "am", "start", "-W", *intent)
    if b"Status: ok" not in result:
        raise Refused("Android did not confirm the launch.")
    return {"requested": action, "foreground": foreground().split("/")[0]}


def initial_setup(request: list[Any]) -> Any:
    if request == ["status"]:
        return {
            "node": os.environ.get("NODE_NAME"),
            "private": False,
            "booted": True,
            "setup_required": True,
            "play_store": None,
            "yuu": None,
        }
    if request[0] not in ("screen", "tap", "swipe"):
        raise Refused("Finish initial USB debugging setup in Settings first.")
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            deadline_ms = int(time.monotonic() * 1000) + 15_000
            sock.settimeout(15)
            sock.connect(str(SETUP))
            sock.sendall(json.dumps([deadline_ms, request]).encode() + b"\n")
            with sock.makefile("rb") as reader:
                body = reader.read(5_000_001)
    except OSError:
        raise Refused("Setup connection ended. Check status.") from None
    if request == ["screen"]:
        if body.startswith(b"\x89PNG\r\n\x1a\n") and len(body) <= 5_000_000:
            return base64.b64encode(body).decode("ascii")
    elif body == b"ok":
        return {"ok": True}
    raise Refused("Setup operation failed. Check status.")


def dispatch(request: Any) -> Any:
    if not isinstance(request, list) or not request or not isinstance(request[0], str):
        raise Refused("Invalid command.")
    action, *args = request
    if (STATE / "private").exists() or (STATE / "login").exists():
        if request == ["status"]:
            return {"private": True}
        raise Refused("Private mode. Only the operator can resume control.")
    if SETUP.is_socket():
        return initial_setup(request)
    if request == ["status"]:
        return {
            "private": False,
            "setup_required": False,
            "node": os.environ.get("NODE_NAME"),
            "booted": adb("shell", "getprop", "sys.boot_completed").strip() == b"1",
            "play_store": installed(STORE),
            "yuu": installed(YUU),
        }
    if request == ["install"]:
        # Play can replace a listing within the same activity. A coordinate
        # tap cannot be bound to a package. Hand off the final action privately.
        if installed(YUU):
            return {"yuu": True, "private": False}
        (STATE / "private").touch(mode=0o600)
        launch("store")
        return {
            "requested": "store",
            "private": True,
            "next": "Confirm Install in the private operator session.",
        }
    if request == ["store"] or request == ["yuu"]:
        return launch(action)

    window = foreground()
    if re.search(
        r"auth|credential|signin|login|password|account|otp|com\.google\.android\.gms/",
        window,
        re.IGNORECASE,
    ):
        raise Refused("Sign-in window. Use private mode.")
    if window.startswith(STORE + "/") and action in {"tap", "swipe", "enter", "text"}:
        raise Refused("Use the private operator session to confirm Play actions.")
    if request == ["ui"]:
        return ui()
    if request == ["screen"]:
        hierarchy()  # Refuse password fields even inside non-login activities.
        png = adb("exec-out", "screencap", "-p")
        if (
            not png.startswith(b"\x89PNG\r\n\x1a\n")
            or len(png) > 5_000_000
            or foreground() != window
        ):
            raise Refused("No stable screen. Retry after the transition.")
        return base64.b64encode(png).decode("ascii")
    if action in KEYS and not args:
        code = {"wake": "WAKEUP", "delete": "DEL"}.get(action, action.upper())
        adb("shell", "input", "keyevent", "KEYCODE_" + code)
    elif action == "text" and len(args) == 1 and isinstance(args[0], str):
        # adb shell interprets a remote command. Reject all shell metacharacters.
        if not re.fullmatch(r"[a-zA-Z0-9 ._@+-]{1,120}", args[0]):
            raise Refused("Only simple non-sensitive text is supported.")
        adb("shell", "input", "text", args[0].replace(" ", "%s"))
    elif action in {"tap", "swipe"}:
        limits = [720, 1280] if action == "tap" else [720, 1280, 720, 1280, 3001]
        if len(args) != len(limits) or any(
            type(n) is not int or n < 0 or n >= limit for n, limit in zip(args, limits)
        ):
            raise Refused("Coordinates or duration out of range.")
        adb("shell", "input", action, *map(str, args))
    else:
        raise Refused("Invalid command.")
    return {"ok": True}


def context() -> ssl.SSLContext:
    # No system trust roots on the server. Pin just the public T3 client leaf.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=str(CLIENT))
    ctx.load_cert_chain(TLS / "tls.crt", TLS / "tls.key")
    return ctx


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(8)
        try:
            # Load per connection so projected cert-manager renewals take effect.
            with context().wrap_socket(self.request, server_side=True) as conn:
                with conn.makefile("rb") as reader:
                    line = reader.readline(1025)
                try:
                    if len(line) > 1024 or not line.endswith(b"\n"):
                        raise Refused("Invalid request length.")
                    with (STATE / "session.lock").open("a") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX)
                        result = {"result": dispatch(json.loads(line))}
                        conn.sendall(json.dumps(result).encode() + b"\n")
                        return
                except Refused as exc:
                    error = str(exc)
                except (
                    ValueError,
                    RecursionError,
                    ET.ParseError,
                    subprocess.TimeoutExpired,
                ):
                    error = "Invalid request or timed out device operation."
                conn.sendall(json.dumps({"error": error}).encode() + b"\n")
        except (ssl.SSLEOFError, ConnectionError):
            # A kubelet TCP readiness probe disconnects before the TLS handshake.
            return
        except (ssl.SSLError, TimeoutError):
            print("Rejected TLS connection or timed out.", file=sys.stderr)


def private_mode(action: str) -> None:
    # Acknowledge only after any in-flight response has drained. Kept on the PVC.
    with (STATE / "session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # Also drain a setup gesture whose bridge disconnected or timed out.
        # The worker rechecks the shared monotonic deadline under this lock.
        if SETUP.is_socket():
            with SETUP.with_suffix(".lock").open("rb") as gesture:
                fcntl.flock(gesture, fcntl.LOCK_EX)
        marker = STATE / "private"
        login = STATE / "login"
        if action == "resume":
            if login.exists():
                sys.exit("Operator login still active. Close scrcpy before resuming.")
            marker.unlink(missing_ok=True)
        elif action in {"pause", "begin-login", "end-login"}:
            marker.touch(mode=0o600)
            if action == "begin-login":
                if SETUP.is_socket():
                    sys.exit("Finish initial setup before login. Agent paused.")
                try:
                    login.touch(mode=0o600, exist_ok=False)
                except FileExistsError:
                    sys.exit("Another operator login is active. Agent still paused.")
            elif action == "end-login":
                login.unlink()
        else:
            sys.exit("Invalid operator command")
    print("Agent resumed" if action == "resume" else "Agent paused")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        private_mode(sys.argv[1])
    elif len(sys.argv) == 1:
        context()
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("0.0.0.0", 8443), Handler) as server:
            server.serve_forever()
    else:
        sys.exit("Use the operator session script.")
