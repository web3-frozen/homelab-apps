"""One-off actions on the foreground Play-installed game on a dedicated Seeker.

Only control.dispatch calls this module, inside the authenticated session lock.
No general display capture, keys, text, file access or arbitrary app launches.
The single return destination is the verified yuu launcher.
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
from pathlib import Path
from typing import Any, NamedTuple

import control as device

DEX = Path(__file__).with_name("SeekerPlay.dex")
DIGEST = "f69e7fcc8bb859cbcf4acec092cadd5f09ba6d50987649a540c26eaaa73fce39"
COMMAND = device.HELPER_COMMAND.replace("@digest@", DIGEST).replace(
    "@class@", "SeekerPlay"
)
FRAME_SECONDS = 30
MAX_PNG = 3_500_000
ACTIONS = (
    "game-status",
    "game-screen",
    "game-tap",
    "game-swipe",
    "game-activity",
    "game-preflight",
    "game-back",
    "game-return-yuu",
)
CAPTURE_CHECKS = frozenset(
    {
        "task_isolation",
        "input_permission",
        "input_register",
        "input_timeout",
        "input_geometry",
        "input_changed",
        "observer_start",
        "observer_connect",
        "observer_flags",
        "observer_windows",
        "observer_changed",
        "window_cache",
        "window_empty",
        "window_game",
        "window_bounds",
        "window_system",
        "window_changed",
        "controls_root",
        "controls_child",
        "controls_owner",
        "controls_policy",
        "controls_changed",
        "snapshot_request",
        "snapshot_policy",
        "snapshot_identity",
        "snapshot_format",
        "snapshot_alpha",
        "snapshot_bitmap",
        "snapshot_encode",
    }
)
_CAPTURE_MARKERS = {b"!" + code.encode("ascii"): code for code in CAPTURE_CHECKS}
# Preflight accepts its own fixed denial markers. No marker is a success,
# and snapshot diagnostics are impossible on this path.
_PREFLIGHT_EARLY_MARKERS = {
    b"!task_isolation": "task_isolation",
    b"!input_changed": "changing",
}
_PREFLIGHT_MARKERS = {
    **_PREFLIGHT_EARLY_MARKERS,
    b"!controls_embedded": "controls_embedded",
    b"!controls_policy": "controls_policy",
    b"!controls_limit": "controls_limit",
    b"!controls_owner": "obstructed",
    b"!observer_changed": "changing",
    b"!controls_changed": "changing",
    b"!window_changed": "changing",
}
_MARKER_LIMIT = max(map(len, _CAPTURE_MARKERS.keys() | _PREFLIGHT_MARKERS.keys()))
PACKAGE = re.compile(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+", re.ASCII)
PRIVATE = re.compile(
    r"auth|credential|sign[ _-]?in|log[ _-]?in|account|pass(?:word|code|key)|"
    r"verif(?:y|ication)|otp\b|one.time|pin[_ ]?code|wallet|seed phrase|recovery phrase|"
    r"password|payment|paywall|checkout|purchase|billing|credit.card|paypal|banking|"
    r"permission|consent|webview|browser|"
    r"edittext|autocomplete|chat|@[\w-]+\.\w+|密碼|密钥|密鑰|驗證|验证|登[入錄录]|"
    r"付款|結帳|结账|購買|购买|錢包|钱包|帳戶|账户|賬戶|授权|授權|助記詞|助记词",
    re.IGNORECASE,
)


class Blocked(Exception):
    """Only these fixed categories can reach the client."""

    def __init__(self, state: str, check: str = ""):
        super().__init__(state)
        self.check = check


class InsetBar(NamedTuple):
    name: bytes
    package: bytes
    uid: bytes
    kind: bytes
    frame: tuple[int, int, int, int]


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
    hidden_bars: tuple[InsetBar, ...]


class Frame(NamedTuple):
    ref: str
    window: Window
    rotation: int
    until: float
    epoch: int
    handset_proof: bytes


# Only the binding lives here. No pixels, UI dumps or package inventory.
_frame: Frame | None = None


def forget() -> None:
    global _frame
    _frame = None


def require(condition: bool, state: str = "obstructed", *, check: str = "") -> None:
    if not condition:
        raise Blocked(state, check)


def single(pattern: bytes, data: bytes, check: str) -> Any:
    matches = re.findall(pattern, data, re.MULTILINE)
    require(len(matches) == 1, check=check)
    return matches[0]


def foreground() -> tuple[bytes, int, int]:
    asleep = device.display_asleep()
    require(asleep is not None, "unavailable")
    require(asleep is False, "asleep")
    guard = device.keyguard_showing()
    require(guard is not None, "unavailable")
    require(guard is False, "locked")
    displays = device.adb("shell", "dumpsys", "window", "displays", timeout=3)
    raw = single(rb"^[ \t]*mCurrentFocus=([^\r\n]+)", displays, "focus").strip()
    size = single(rb"\bcur=(\d+x\d+)\b", displays, "display_size")
    require(size in (b"1200x2670", b"2670x1200"), "unsupported")
    width, height = map(int, size.split(b"x"))
    return raw, width, height


def main_window(body: bytes, app: str, activity: str) -> tuple[int, bytes]:
    task = single(rb"^[ \t]*mDisplayId=0 taskId=([1-9]\d{0,8})\b", body, "task")
    require(body.count(b"taskId=") == 1, check="task")
    record = single(rb"^[ \t]*mActivityRecord=([^\r\n]+)", body, "activity")
    owner = re.fullmatch(
        rb"ActivityRecord\{([a-fA-F0-9]+) u0 ([\w.]+/[\w.$]+) t(\d+)\}", record
    )
    if not owner:
        raise Blocked("obstructed", "activity_format")
    require(owner[3] == task, check="activity_task")
    require(
        device.component_name(owner[2].decode("ascii")) == (app, activity),
        check="activity_identity",
    )
    require(
        body.count(b"mObscured=") == 1
        and re.search(
            rb"(?m)^[ \t]*mViewVisibility=0x0 mHaveFrame=true mObscured=false[ \t]*\r?$",
            body,
        )
        is not None,
        check="app_obscured" if b"mObscured=true" in body else "app_visibility",
    )
    params = body.partition(b"paramsForRotation:")[0]
    kind = single(rb"^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params, "app_layout")
    require(
        kind == b"BASE_APPLICATION",
        check="app_secondary" if kind == b"APPLICATION" else "app_type",
    )
    flags = single(rb"^[ \t]*fl=([^\r\n]+)", params, "app_flags")
    require(not re.search(rb"\b(?:SECURE|SHOW_WALLPAPER)\b", flags), "sensitive")
    require(
        not re.search(
            rb"\b(?:NOT_TOUCHABLE|NOT_FOCUSABLE|NOT_TOUCH_MODAL|WATCH_OUTSIDE_TOUCH|SHOW_WHEN_LOCKED)\b",
            flags,
        ),
        check="app_lock_flag" if b"SHOW_WHEN_LOCKED" in flags else "app_input",
    )
    require(
        not re.search(
            rb"(?m)^[ \t]*(?:mParentWindow|mTouchableInsets|touchable region)=", body
        ),
        check="app_insets",
    )
    return int(task), owner[1]


def check_hidden_bar(
    name: bytes,
    body: bytes,
    package: bytes,
    uid: bytes,
    frame: tuple[int, int, int, int],
    size: tuple[int, int],
) -> InsetBar:
    # Android 16 WindowState.isVisible checks the app's requested insets
    # visibility. isOnScreen can stay true for the same system bar. Only a
    # proven system edge can take this path, and it remains fully reserved.
    title = re.fullmatch(
        rb"Window\{[a-fA-F0-9]+ u0 (StatusBar|NavigationBar0|Taskbar)\}", name
    )
    if not title:
        raise Blocked("obstructed", "transition_above")
    require(
        not re.search(
            rb"(?m)^[ \t]*(?:mParentWindow|mActivityRecord|mAnimatingExit|mIsSurfacePositionPaused)=",
            body,
        )
        and not re.search(rb"\btaskId=", body),
        check="bar_parent",
    )
    require(
        re.findall(rb"(?m)^[ \t]*mViewVisibility=([^\r\n]+)", body)
        == [b"0x0 mHaveFrame=true mObscured=false"],
        check="bar_visibility",
    )
    params = body.partition(b"paramsForRotation:")[0]
    kind = single(rb"^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params, "bar_layout")
    flags = single(rb"^[ \t]*fl=([^\r\n]+)", params, "bar_layout")
    require(re.search(rb"\bNOT_FOCUSABLE\b", flags) is not None, check="bar_flags")
    bar = InsetBar(name, package, uid, kind, frame)
    if title[1] == b"Taskbar":
        # The ordinary Taskbar branch checks the current system launcher,
        # type, bounds and touch region before accepting this window.
        return bar
    require(package == b"com.android.systemui" and int(uid) < 100000, check="bar_owner")
    width, height = size
    x1, y1, x2, y2 = frame
    if title[1] == b"StatusBar":
        require(
            kind == b"STATUS_BAR" and (x1, y1, x2) == (0, 0, width) and 0 < y2 <= 180,
            check="bar_layout",
        )
    else:
        require(
            kind == b"NAVIGATION_BAR"
            and (
                ((x1, x2, y2) == (0, width, height) and height - 220 <= y1 < height)
                or (
                    (y1, y2) == (0, height)
                    and (
                        (x1 == 0 and 0 < x2 <= 220)
                        or (x2 == width and width - 220 <= x1 < width)
                    )
                )
            ),
            check="bar_layout",
        )
    try:
        device.check_bar_region(body, frame)
    except device.Refused:
        raise Blocked("obstructed", "bar_region") from None
    try:
        device.verify_system_uid("com.android.systemui", uid)
    except device.Refused:
        raise Blocked("obstructed", "bar_owner") from None
    return bar


def window() -> Window:
    identity, width, height = foreground()
    focus = re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 ([\w.]+/[\w.$]+)\}", identity)
    if not focus:
        raise Blocked("obstructed", "focus")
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
    require(len(dump) <= 4_000_000, check="window_list")
    sections = re.split(rb"(?m)^[ \t]*Window #", dump)[1:]
    require(0 < len(sections) <= 300, check="window_list")
    # Neither a display edge nor a system control belongs to the game.
    left, top, right, bottom = 24, 24, width - 24, height - 24
    main = None
    taskbar = False
    hidden_bars: list[InsetBar] = []
    for index, section in enumerate(sections):
        header, _, body = section.partition(b"\n")
        prefix = str(index).encode() + b" "
        require(
            header.startswith(prefix) and header.rstrip().endswith(b"}:"),
            check="window_header",
        )
        name = header[len(prefix) :].rstrip()[:-1]
        on_screen = single(rb"^[ \t]*isOnScreen=([^\r\n]+)", body, "window_visibility")
        visible = single(rb"^[ \t]*isVisible=([^\r\n]+)", body, "window_visibility")
        if on_screen == visible == b"false" and name != identity:
            continue
        hidden = on_screen == b"true" and visible == b"false" and name != identity
        if hidden:
            require(main is None, check="transition_below")
        elif on_screen == b"false" and visible == b"true" and name != identity:
            raise Blocked(
                "obstructed", "detached_above" if main is None else "detached_below"
            )
        else:
            require(on_screen == visible == b"true", check="window_transition")
        require(
            single(rb"^[ \t]*mHasSurface=(\w+)\b", body, "window_surface") == b"true",
            check="window_surface",
        )
        require(
            single(rb"^[ \t]*mDisplayId=(\d+)\b", body, "window_display") == b"0",
            check="window_display",
        )
        owners = device.WINDOW_OWNER.findall(body)
        frames = device.WINDOW_FRAME.findall(body)
        require(len(owners) == 1, check="window_owner")
        require(len(frames) == 1, check="window_frame")
        uid, package = owners[0]
        x1, y1, x2, y2 = map(int, frames[0])
        if hidden:
            bar_info = check_hidden_bar(
                name, body, package, uid, (x1, y1, x2, y2), (width, height)
            )
            require(
                all(other.kind != bar_info.kind for other in hidden_bars),
                check="bar_layout",
            )
            hidden_bars.append(bar_info)
        if name == identity:
            require(
                main is None
                and package == app.encode()
                and bool(re.fullmatch(rb"1[0-9]{4}", uid)),
                check="app_owner",
            )
            require(
                (x1, y1, x2, y2) == (0, 0, width, height),
                check="app_edge"
                if 0 <= x1 <= 220
                and 0 <= y1 <= 180
                and width - 220 <= x2 <= width
                and height - 220 <= y2 <= height
                else "app_bounds",
            )
            task, record = main_window(body, app, activity)
            main = int(uid), task, record
            continue
        if re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 Taskbar\}", name):
            require(not taskbar, check="taskbar")
            try:
                edge = device.check_taskbar(body, (x1, y1, x2, y2), (width, height))
                device.verify_taskbar_owner(package, uid)
            except device.Refused:
                # The shared checks intentionally conceal an untrusted owner
                # as an arbitrary overlay. Only identify this validation step.
                raise Blocked("unavailable", "taskbar") from None
            if edge == "left":
                left = max(left, x2)
            elif edge == "right":
                right = min(right, x1)
            else:
                bottom = min(bottom, y1)
            taskbar = True
            continue
        misplaced = "layer_above" if main is None else "layer_below"
        require(
            package in (b"android", b"com.android.systemui") and int(uid) < 100000,
            check=misplaced,
        )
        if device.screen_decoration(name, package, body):
            continue
        params = body.partition(b"paramsForRotation:")[0]
        kind = single(
            rb"^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params, "system_layout"
        )
        bar = kind in (b"STATUS_BAR", b"NAVIGATION_BAR")
        require(
            0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height,
            check="system_bar_bounds" if bar else "system_bounds",
        )
        if kind == b"STATUS_BAR" and y2 <= 180:
            top = max(top, y2)
        elif kind == b"NAVIGATION_BAR" and y1 >= height - 220:
            bottom = min(bottom, y1)
        elif kind == b"NAVIGATION_BAR" and x2 <= 220:
            left = max(left, x2)
        elif kind == b"NAVIGATION_BAR" and x1 >= width - 220:
            right = min(right, x1)
        else:
            raise Blocked("obstructed", "system_bar" if bar else misplaced)
    if main is None:
        raise Blocked("obstructed", "app_missing")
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
        tuple(hidden_bars),
    )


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
) -> tuple[int, bytes]:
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
            if action in ("game-screen", "game-preflight") and first == b"!":
                # Never release the helper or read an image on this path.
                # Require the entire fixed marker followed by EOF.
                proc.stdin.close()
                marker = first
                deadline = time.monotonic() + device.display_timeout(2)
                while len(marker) <= _MARKER_LIMIT:
                    remaining = deadline - time.monotonic()
                    if (
                        remaining <= 0
                        or not select.select([proc.stdout], [], [], remaining)[0]
                    ):
                        break
                    part = proc.stdout.read(_MARKER_LIMIT + 1 - len(marker))
                    if not part:
                        if action == "game-preflight":
                            # The observer has not been released yet.
                            raise Blocked(
                                "unavailable", _PREFLIGHT_EARLY_MARKERS.get(marker, "")
                            )
                        raise Blocked("unavailable", _CAPTURE_MARKERS.get(marker, ""))
                    marker += part
                raise Blocked("unavailable")
            require(
                first in (b"0", b"1", b"2", b"3"), "unavailable", check="handset_start"
            )
            rotation = int(first)
            require((rotation % 2 == 0) == (target.width == 1200), check="rotation")
            if frame:
                require(rotation == frame.rotation)
            require(window() == target, check="changed")
            if frame:
                require(
                    time.monotonic() < frame.until
                    and frame.epoch == device.STATE.stat().st_mtime_ns
                )
            release = b"\x01"
            if frame:
                # The handset rechecks its own view immediately before DOWN.
                # Neither the UI nor this digest is supplied by the CLI.
                release += frame.handset_proof
            if hold is not None:
                # The request may have queued behind a capture or waited on
                # Android. The handset checks the same deadline before acting.
                check_hold(hold)
                release += struct.pack(">q", hold)
            output, _ = proc.communicate(
                input=release, timeout=device.display_timeout(5)
            )
            if action == "game-screen" and output.startswith(b"!"):
                raise Blocked("unavailable", _CAPTURE_MARKERS.get(output, ""))
            require(proc.returncode == 0, "unavailable", check="handset_finish")
            return rotation, output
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
    returning = action == "game-return-yuu"
    if action in ("game-tap", "game-swipe", "game-back") or returning:
        # Consume before checking the USB transport, including on failure.
        frame, _frame = _frame, None
        expected_len = {
            "game-back": 1,
            "game-return-yuu": 2,
            "game-tap": 3,
            "game-swipe": 6,
        }[action]
        if (
            frame is None
            or len(args) != expected_len
            or args[0] != frame.ref
            or time.monotonic() >= frame.until
            or (returning and args[1] != frame.window.app)
            or (not returning and any(type(n) is not int for n in args[1:]))
        ):
            raise Blocked("unavailable")
        if not returning:
            coords = args[1:]
    elif action in ("game-screen", "game-activity", "game-preflight"):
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
    if returning:
        require(device.yuu_installer() == "play")
        intent = device.yuu_main_intent()
    target = window()
    if frame:
        require(frame.window == target)
    if action in ("game-screen", "game-activity", "game-preflight"):
        require(args[0] == target.app)
    rotation, data = run(target, action, coords, frame, hold)
    if returning:
        # A distinct response verifies the handset frame without sending a
        # key or touching the game. Resolve the fixed intent before this check.
        if frame is None or data != b"R" or rotation != frame.rotation:
            raise Blocked("unavailable")
        require(
            window() == target
            and frame.epoch == device.STATE.stat().st_mtime_ns
            and time.monotonic() < frame.until
        )
        result_raw = device.adb("shell", "am", "start", "-W", "--user", "0", *intent)
        require(b"Status: ok" in result_raw.splitlines(), "unavailable")
        return {"ok": True}
    if action == "game-preflight":
        # A distinct one-byte reply, never a frame proof or an input ACK.
        if data != b"C":
            raise Blocked("unavailable", _PREFLIGHT_MARKERS.get(data, ""))
        require(window() == target, check="changed")
        return {"check": "controls_clear"}
    if _frame and (_frame.window != target or _frame.rotation != rotation):
        forget()
    if action != "game-screen":
        require(data == b"K", "unavailable", check="handset_finish")
    if action not in ("game-status", "game-screen"):
        return {"ok": True}

    require(window() == target, check="changed")
    width, height = target.width // 2, target.height // 2
    result: dict[str, Any] = {"package": target.app, "width": width, "height": height}
    if action == "game-status":
        return {"state": "ready", **result}
    # Handset elapsed-time expiry (8 bytes) and control + geometry digest (32).
    handset_proof, data = data[:40], data[40:]
    require(len(handset_proof) == 40 and struct.unpack_from(">q", handset_proof)[0] > 0)
    check_png(data, width, height)
    ref = secrets.token_hex(12)
    _frame = Frame(
        ref,
        target,
        rotation,
        time.monotonic() + FRAME_SECONDS,
        device.STATE.stat().st_mtime_ns,
        handset_proof,
    )
    return {**result, "frame": ref, "png": base64.b64encode(data).decode("ascii")}


# An allowlist on each side prevents names, focus strings, exception details,
# window text and package identifiers from reaching diagnostic output.
CHECKS = frozenset(
    [
        "ready",
        "asleep",
        "locked",
        "unavailable",
        "unsupported",
        "not_game",
        "sensitive",
        "obstructed",
        "focus",
        "display_size",
        "task",
        "activity",
        "activity_format",
        "activity_task",
        "activity_identity",
        "app_obscured",
        "app_visibility",
        "app_layout",
        "app_type",
        "app_secondary",
        "app_flags",
        "app_input",
        "app_lock_flag",
        "app_insets",
        "app_owner",
        "system_bar_bounds",
        "app_edge",
        "app_bounds",
        "app_missing",
        "window_list",
        "window_header",
        "window_visibility",
        "window_transition",
        "transition_above",
        "transition_below",
        "detached_above",
        "detached_below",
        "bar_parent",
        "bar_visibility",
        "bar_layout",
        "bar_flags",
        "bar_owner",
        "bar_region",
        "window_surface",
        "window_display",
        "window_owner",
        "window_frame",
        "taskbar",
        "decoration",
        "layer_above",
        "layer_below",
        "system_layout",
        "system_bounds",
        "system_bar",
        "rotation",
        "changed",
        "handset_start",
        "handset_finish",
    ]
)


def dispatch(request: list[Any]) -> dict[str, Any]:
    action, *args = request
    diagnostic = request == ["game-diagnose"]
    state = "unavailable"
    check = ""
    budget = device._display_deadline.set(time.monotonic() + 28)
    try:
        if diagnostic:
            # Run exactly the same identity checks as status. No UI, pixels,
            # activity signals or input. Do not expose even a verified package.
            operation("game-status", [])
            return {"check": "ready"}
        return operation(action, args)
    except Blocked as exc:
        state = str(exc)
        check = exc.check
    except device.Refused as exc:
        if str(exc).startswith("window_decoration"):
            check = "decoration"
    except (
        OSError,
        subprocess.TimeoutExpired,
        ValueError,
    ):
        state = "unavailable"
    finally:
        device._display_deadline.reset(budget)
    forget()
    if diagnostic:
        code = check or state
        return {"check": code if code in CHECKS else "unavailable"}
    if request == ["game-status"]:
        return {"state": state}
    if action == "game-preflight" and len(args) == 1:
        if check in _PREFLIGHT_MARKERS.values():
            return {"check": check}
        if check == "changed":
            return {"check": "changing"}
        return {"check": "obstructed" if state == "obstructed" else "unavailable"}
    if action == "game-screen" and check in CAPTURE_CHECKS:
        raise device.Refused("Game capture failed. " + check)
    raise device.Refused(
        "Game operation unavailable. Check the game and request a new frame."
    )
