"""One-off actions on the foreground Play-installed game on a dedicated Seeker.

Only control.dispatch calls this module, inside the authenticated session lock.
No raw ADB, general display capture, keys, text, file access or app launches.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import select
import struct
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, NamedTuple

import control as device

DEX = Path(__file__).with_name("SeekerPlay.dex")
DIGEST = "397ef6460cfcdc25f28f2eb2d0f1a1248a5fcd2a06c1b07bdead7ca76be0fd6d"
COMMAND = device.HELPER_COMMAND.replace("@digest@", DIGEST).replace(
    "@class@", "SeekerPlay"
)
FRAME_SECONDS = 30
MAX_PNG = 3_500_000
ACTIONS = ("game-status", "game-screen", "game-tap", "game-swipe", "game-activity")
PACKAGE = re.compile(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+", re.ASCII)
PRIVATE = re.compile(
    r"auth|credential|sign[ _-]?in|log[ _-]?in|account|pass(?:word|code|key)|"
    r"verif(?:y|ication)|otp\b|one.time|pin[_ ]?code|wallet|seed phrase|recovery phrase|"
    r"password|payment|paywall|checkout|purchase|billing|credit.card|paypal|banking|"
    r"permission|consent|webview|browser|adactivity|interstitial|rewarded.?ad|"
    r"edittext|autocomplete|chat|@[\w-]+\.\w+|密碼|密钥|密鑰|驗證|验证|登[入錄录]|"
    r"付款|結帳|结账|購買|购买|錢包|钱包|帳戶|账户|賬戶|授权|授權|助記詞|助记词",
    re.IGNORECASE,
)


class Blocked(Exception):
    """Only these fixed categories can reach the client."""


class Window(NamedTuple):
    app: str
    activity: str
    uid: int
    task: int
    identity: bytes
    record: bytes
    width: int
    height: int
    bounds: tuple[int, int, int, int]


class Frame(NamedTuple):
    ref: str
    window: Window
    rotation: int
    until: float
    epoch: int
    controls: bytes
    handset_controls: bytes


# Only the binding lives here. No pixels, UI dumps or package inventory.
_frame: Frame | None = None


def forget() -> None:
    global _frame
    _frame = None


def require(condition: bool, state: str = "obstructed") -> None:
    if not condition:
        raise Blocked(state)


def single(pattern: bytes, data: bytes) -> Any:
    matches = re.findall(pattern, data, re.MULTILINE)
    require(len(matches) == 1)
    return matches[0]


def foreground() -> tuple[bytes, int, int]:
    asleep = device.display_asleep()
    require(asleep is not None, "unavailable")
    require(asleep is False, "asleep")
    guard = device.keyguard_showing()
    require(guard is not None, "unavailable")
    require(guard is False, "locked")
    displays = device.adb("shell", "dumpsys", "window", "displays", timeout=3)
    raw = single(rb"^[ \t]*mCurrentFocus=([^\r\n]+)", displays).strip()
    size = single(rb"\bcur=(\d+x\d+)\b", displays)
    require(size in (b"1200x2670", b"2670x1200"), "unsupported")
    width, height = map(int, size.split(b"x"))
    return raw, width, height


def main_window(body: bytes, app: str, activity: str) -> tuple[int, bytes]:
    task = single(rb"^[ \t]*mDisplayId=0 taskId=([1-9]\d{0,8})\b", body)
    require(body.count(b"taskId=") == 1)
    record = single(rb"^[ \t]*mActivityRecord=([^\r\n]+)", body)
    owner = re.fullmatch(
        rb"ActivityRecord\{([a-fA-F0-9]+) u0 ([\w.]+/[\w.$]+) t(\d+)\}", record
    )
    if (
        not owner
        or owner[3] != task
        or device.component_name(owner[2].decode("ascii")) != (app, activity)
    ):
        raise Blocked("obstructed")
    require(
        body.count(b"mObscured=") == 1
        and re.search(
            rb"(?m)^[ \t]*mViewVisibility=0x0 mHaveFrame=true mObscured=false[ \t]*\r?$",
            body,
        )
        is not None
    )
    params = body.partition(b"paramsForRotation:")[0]
    require(
        single(rb"^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params) == b"BASE_APPLICATION"
    )
    flags = single(rb"^[ \t]*fl=([^\r\n]+)", params)
    require(not re.search(rb"\bSECURE\b", flags), "sensitive")
    require(
        not re.search(
            rb"\b(?:NOT_TOUCHABLE|NOT_FOCUSABLE|NOT_TOUCH_MODAL|WATCH_OUTSIDE_TOUCH|SHOW_WHEN_LOCKED)\b",
            flags,
        )
    )
    require(
        not re.search(
            rb"(?m)^[ \t]*(?:mParentWindow|mTouchableInsets|touchable region)=", body
        )
    )
    return int(task), owner[1]


def window() -> Window:
    identity, width, height = foreground()
    focus = re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 ([\w.]+/[\w.$]+)\}", identity)
    if not focus:
        raise Blocked("obstructed")
    app, activity = device.component_name(focus[1].decode("ascii"))
    require(
        len(app) <= 160
        and bool(PACKAGE.fullmatch(app))
        and app != device.YUU
        and not app.startswith(("android.", "com.android.", "com.google.android.")),
        "not_game",
    )
    require(len(activity) <= 255 and not PRIVATE.search(activity), "sensitive")
    dump = device.adb("shell", "dumpsys", "window", "windows", timeout=3)
    require(len(dump) <= 4_000_000)
    sections = re.split(rb"(?m)^[ \t]*Window #", dump)[1:]
    require(0 < len(sections) <= 300)
    # Neither a display edge nor a system control belongs to the game.
    left, top, right, bottom = 24, 24, width - 24, height - 24
    main = None
    taskbar = False
    for index, section in enumerate(sections):
        header, _, body = section.partition(b"\n")
        prefix = str(index).encode() + b" "
        require(header.startswith(prefix) and header.rstrip().endswith(b"}:"))
        name = header[len(prefix) :].rstrip()[:-1]
        on_screen = single(rb"^[ \t]*isOnScreen=([^\r\n]+)", body)
        visible = single(rb"^[ \t]*isVisible=([^\r\n]+)", body)
        if on_screen == visible == b"false" and name != identity:
            continue
        require(on_screen == visible == b"true")
        require(single(rb"^[ \t]*mHasSurface=(\w+)\b", body) == b"true")
        require(single(rb"^[ \t]*mDisplayId=(\d+)\b", body) == b"0")
        owners = device.WINDOW_OWNER.findall(body)
        frames = device.WINDOW_FRAME.findall(body)
        require(len(owners) == len(frames) == 1)
        uid, package = owners[0]
        x1, y1, x2, y2 = map(int, frames[0])
        if name == identity:
            require(
                main is None
                and package == app.encode()
                and bool(re.fullmatch(rb"1[0-9]{4}", uid))
            )
            require((x1, y1, x2, y2) == (0, 0, width, height))
            task, record = main_window(body, app, activity)
            main = int(uid), task, record
            continue
        if re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 Taskbar\}", name):
            require(not taskbar)
            device.check_taskbar(body, (x1, y1, x2, y2), (width, height))
            device.verify_taskbar_owner(package, uid)
            bottom = min(bottom, y1)
            taskbar = True
            continue
        require(package in (b"android", b"com.android.systemui") and int(uid) < 100000)
        if device.screen_decoration(name, package, body):
            continue
        params = body.partition(b"paramsForRotation:")[0]
        kind = single(rb"^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params)
        require(0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height)
        if kind == b"STATUS_BAR" and y2 <= 180:
            top = max(top, y2)
        elif kind == b"NAVIGATION_BAR" and y1 >= height - 220:
            bottom = min(bottom, y1)
        elif kind == b"NAVIGATION_BAR" and x2 <= 220:
            left = max(left, x2)
        elif kind == b"NAVIGATION_BAR" and x1 >= width - 220:
            right = min(right, x1)
        else:
            raise Blocked("obstructed")
    if main is None:
        raise Blocked("obstructed")
    return Window(
        app,
        activity,
        main[0],
        main[1],
        identity,
        main[2],
        width,
        height,
        (left, top, right, bottom),
    )


def public_ui(target: Window, rotation: int) -> bytes:
    # Only after the handset has attested to this particular Play game. Do
    # not persist, echo or return a hierarchy, even on XML/transport errors.
    tree = device.read_hierarchy()
    require(
        tree.tag == "hierarchy"
        and tree.get("rotation") == str(rotation)
        and len(tree) > 0
    )
    controls = hashlib.sha256()
    for node in tree.iter():
        if node is tree:
            continue
        require(node.tag == "node" and node.get("package") == target.app)
        require(
            node.get("password") == "false" and node.get("editable") != "true",
            "sensitive",
        )
        for field in ("class", "resource-id", "text", "content-desc", "hint"):
            value = node.get(field, "")
            if field == "resource-id":
                value = value.removeprefix(target.app + ":id/")
            require(len(value) <= 2048 and not PRIVATE.search(value), "sensitive")
        # A menu can change without replacing its activity. Bind all exposed
        # controls, order, nesting, labels and geometry, retaining no UI text.
        controls.update(repr((len(node), sorted(node.items()))).encode())
    return controls.digest()


def parameters(target: Window, action: str, coords: list[int]) -> bytes:
    def string(value: str) -> bytes:
        # ASCII names are a strict subset of DataInputStream.readUTF().
        return struct.pack(">H", len(value)) + value.encode("ascii")

    points = [0, 0, 0, 0, 0]
    if action in ("game-tap", "game-swipe"):
        x1, y1, x2, y2, duration = (
            [*coords, *coords, 0] if action == "game-tap" else coords
        )
        if action == "game-swipe":
            require(80 <= duration <= 1000 and (x1, y1) != (x2, y2))
        left, top, right, bottom = target.bounds
        for index, value in enumerate((x1, y1, x2, y2)):
            native = value * 2 + 1
            require(
                left <= native < right if index % 2 == 0 else top <= native < bottom
            )
            points[index] = native
        points[4] = duration
    return (
        struct.pack(
            ">B9i",
            ACTIONS.index(action),
            target.uid,
            target.task,
            target.width,
            target.height,
            *points,
        )
        + string(target.app)
        + string(target.activity)
    )


def check_hold(until_ms: int) -> None:
    now_ms = time.time_ns() // 1_000_000
    require(type(until_ms) is int and now_ms < until_ms <= now_ms + 600_000)


def run(
    target: Window,
    action: str,
    coords: list[int],
    frame: Frame | None,
    hold: int | None,
) -> tuple[int, bytes, bytes]:
    payload = DEX.read_bytes()
    require(hashlib.sha256(payload).hexdigest() == DIGEST, "unavailable")
    # No caller-supplied argument (not even the app name) is part of the shell command.
    command = COMMAND.replace("@size@", str(len(payload)))
    packet = payload + parameters(target, action, coords)
    with subprocess.Popen(
        [*device.adb_prefix(), "shell", "-T", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as proc:
        try:
            if (
                proc.stdin is None
                or proc.stdout is None
                or proc.stdin.write(packet) != len(packet)
            ):
                raise Blocked("unavailable")
            if not select.select([proc.stdout], [], [], device.display_timeout(5))[0]:
                raise Blocked("unavailable")
            first = proc.stdout.read(1)
            if first == b"N":
                raise Blocked("not_game")
            require(first in (b"0", b"1", b"2", b"3"), "unavailable")
            rotation = int(first)
            require((rotation % 2 == 0) == (target.width == 1200))
            if frame:
                require(rotation == frame.rotation)
            controls = public_ui(target, rotation) if action != "game-status" else b""
            require(window() == target)
            if frame:
                require(
                    time.monotonic() < frame.until
                    and frame.epoch == device.STATE.stat().st_mtime_ns
                    and frame.controls == controls
                )
            release = b"\x01"
            if frame:
                # The handset rechecks its own view immediately before DOWN.
                # Neither the UI nor this digest is supplied by the CLI.
                release += frame.handset_controls
            if hold is not None:
                # The request may have queued behind a capture or waited on
                # Android. The handset checks the same deadline before acting.
                check_hold(hold)
                release += struct.pack(">q", hold)
            output, _ = proc.communicate(
                input=release, timeout=device.display_timeout(5)
            )
            require(proc.returncode == 0, "unavailable")
            return rotation, output, controls
        finally:
            if proc.poll() is None:
                # Close without the release byte. The shell's EXIT trap removes
                # only this invocation's temporary DEX, never any user data.
                if proc.stdin is not None:
                    proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()


def check_png(data: bytes, width: int, height: int) -> None:
    require(
        45 <= len(data) <= MAX_PNG
        and data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        and data[16:24] == struct.pack(">II", width, height)
        and data.endswith(b"\0\0\0\0IEND\xaeB\x60\x82"),
        "unavailable",
    )


def operation(action: str, args: list[Any]) -> dict[str, Any]:
    global _frame
    frame = None
    hold = None
    coords: list[int] = []
    if action in ("game-tap", "game-swipe"):
        # Consume before checking the USB transport, including on failure.
        frame, _frame = _frame, None
        if (
            frame is None
            or len(args) != (3 if action == "game-tap" else 6)
            or args[0] != frame.ref
            or time.monotonic() >= frame.until
            or any(type(n) is not int for n in args[1:])
        ):
            raise Blocked("unavailable")
        coords = args[1:]
    elif action in ("game-screen", "game-activity"):
        require(
            len(args) == (2 if action == "game-activity" else 1)
            and isinstance(args[0], str)
            and len(args[0]) <= 160
            and bool(PACKAGE.fullmatch(args[0]))
        )
        if action == "game-activity":
            hold = args[1]
            check_hold(hold)
    else:
        require(action == "game-status" and not args)
    device.verify_seeker()
    require(
        device.adb("shell", "getprop", "ro.build.version.release", timeout=2).strip()
        == b"16",
        "unsupported",
    )
    require(
        device.adb("shell", "getprop", "sys.boot_completed", timeout=2).strip() == b"1",
        "unavailable",
    )
    target = window()
    if frame:
        require(frame.window == target)
    if action in ("game-screen", "game-activity"):
        require(args[0] == target.app)
    rotation, data, controls = run(target, action, coords, frame, hold)
    if _frame and (_frame.window != target or _frame.rotation != rotation):
        forget()
    if action != "game-screen":
        require(data == b"K", "unavailable")
    if action not in ("game-status", "game-screen"):
        return {"ok": True}

    require(window() == target)
    width, height = target.width // 2, target.height // 2
    result: dict[str, Any] = {"package": target.app, "width": width, "height": height}
    if action == "game-status":
        return {"state": "ready", **result}
    handset_controls, data = data[:32], data[32:]
    check_png(data, width, height)
    require(public_ui(target, rotation) == controls)
    require(window() == target)
    ref = secrets.token_hex(12)
    _frame = Frame(
        ref,
        target,
        rotation,
        time.monotonic() + FRAME_SECONDS,
        device.STATE.stat().st_mtime_ns,
        controls,
        handset_controls,
    )
    return {**result, "frame": ref, "png": base64.b64encode(data).decode("ascii")}


def dispatch(request: list[Any]) -> dict[str, Any]:
    action, *args = request
    state = "unavailable"
    budget = device._display_deadline.set(time.monotonic() + 28)
    try:
        return operation(action, args)
    except Blocked as exc:
        state = str(exc)
    except (
        device.Refused,
        OSError,
        subprocess.TimeoutExpired,
        ValueError,
        ET.ParseError,
    ):
        state = "unavailable"
    finally:
        device._display_deadline.reset(budget)
    forget()
    if request == ["game-status"]:
        return {"state": state}
    raise device.Refused(
        "Game operation unavailable. Check the game and request a new frame."
    )
