"""Private, single-device UI bridge. No remote shell, file access or APK upload."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import select
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Literal, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))  # read-only ConfigMap, -I -S
import yuu_apk

YUU = "com.yuurewards.app"
STORE = "com.android.vending"
ADB = "/opt/android/platform-tools/adb"
BACKEND = os.environ.get("ANDROID_BACKEND", "emulator")
if BACKEND not in ("emulator", "seeker"):
    raise RuntimeError("Unknown phone backend.")
PHYSICAL = BACKEND == "seeker"
STATE = Path("/state")
WEB = Path("/handoff")  # tmpfs shared only with the browser sidecar
OPERATOR = "android.dummysui.monster"
TLS = Path("/tls")
CLIENT = Path("/control/client.crt")
SETUP = Path("/setup/phone.sock")
KEYS = {"home", "back", "enter", "wake", "delete"}
# Cover the 45s install, 20s package lookup and 5 min of client confirmation.
INSTALL_GUARD_SECONDS = 420
download: yuu_apk.Download | None = None


class Refused(Exception):
    """Only these fixed messages may be sent to a client."""


@contextmanager
def locked() -> Iterator[None]:
    # Covers the last bytes of a response as well as device access. A newly
    # started operator must never overlap an in-flight agent command.
    with (STATE / "session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def operator_check() -> dict[str, bool]:
    # Non-interactive check from the same egress as the viewer's token exchange.
    # Never follow a redirect, start a login, send credentials or return headers.
    conn = http.client.HTTPSConnection(
        OPERATOR, timeout=12, context=ssl.create_default_context()
    )
    try:
        conn.request(
            "HEAD",
            "/",
            headers={"User-Agent": "Android-operator/1", "Cache-Control": "no-cache"},
        )
        response = conn.getresponse()
        if response.status == 204 and response.getheader("X-Android-Viewer") == "ready":
            return {"viewer": True}
        raise Refused(
            f"Operator preflight returned HTTP {response.status}. Check the tunnel, home IP and Authentik."
        )
    except (OSError, http.client.HTTPException):
        raise Refused(
            "Operator preflight failed. Check DNS, TLS and the tunnel."
        ) from None
    finally:
        conn.close()


def adb_prefix() -> list[str]:
    """Select the single USB transport or the fixed local emulator, never a fallback."""
    return [
        ADB,
        "-H",
        "127.0.0.1",
        "-P",
        "5037",
        *(["-d"] if PHYSICAL else ["-s", "emulator-5554"]),
    ]


_display_deadline: ContextVar[float | None] = ContextVar(
    "display_deadline", default=None
)


def display_timeout(limit: float) -> float:
    """Share one time budget across the nested probes of a display signal."""
    until = _display_deadline.get()
    if until is None:
        return limit
    remaining = until - time.monotonic()
    if remaining <= 0:
        raise Refused("Display activity expired.")
    return min(limit, remaining)


def adb(*args: str, timeout: int | None = None) -> bytes:
    # Explicit host and serial. Never log the arguments, output or UI.
    if timeout is None:
        slow = "uiautomator" in args or "-W" in args or "install-multiple" in args
        timeout = 45 if slow else 20
    result = subprocess.run(
        [*adb_prefix(), *args],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=False,
        timeout=display_timeout(timeout),
    )
    if result.returncode:
        raise Refused("Device operation failed. Check boot and ADB readiness.")
    return result.stdout


SEEKER_SIZE = (1200, 2670)
LOCKED = "Unlock the Seeker locally and keep it in portrait orientation."
OFF_SCREEN = "Use the dedicated Seeker with yuu or the home screen visible."


def verify_seeker() -> None:
    if (
        adb("shell", "getprop", "ro.product.model", timeout=3).strip() != b"Seeker"
        or adb("shell", "wm", "size", timeout=3).strip() != b"Physical size: 1200x2670"
    ):
        raise Refused("Unverified Seeker model or display size.")


def component_name(value: str) -> tuple[str, str]:
    match = re.fullmatch(r"([a-zA-Z][a-zA-Z0-9._]*)/([a-zA-Z0-9_.$]+)", value)
    if not match or match[1] == "android":
        raise Refused(OFF_SCREEN)
    package, activity = match.groups()
    return package, package + activity if activity.startswith(".") else activity


def home_component() -> tuple[str, str]:
    # Resolve the current user's launcher. Never infer it from a caller's string.
    data = adb(
        "shell",
        "cmd",
        "package",
        "resolve-activity",
        "--brief",
        "--user",
        "0",
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.HOME",
        timeout=3,
    )
    lines = data.strip().splitlines()

    if not lines:
        raise Refused(OFF_SCREEN)
    return component_name(lines[-1].decode("ascii", "replace"))


def physical_home(window: str) -> bool:
    return home_component() == component_name(window)


def check_taskbar(
    body: bytes,
    frame: tuple[int, int, int, int],
    size: tuple[int, int] = SEEKER_SIZE,
) -> Literal["left", "right", "bottom"]:
    """Android 16's system launcher can own the phone navigation bar."""
    # Only the current orientation's LayoutParams apply. Other rotations
    # include their own type and flag lines in a nested section.
    params = body.partition(b"paramsForRotation:")[0]
    kinds = re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params)
    flags = re.findall(rb"(?m)^[ \t]*fl=([^\r\n]+)", params)
    if kinds not in ([b"NAVIGATION_BAR"], [b"NAVIGATION_BAR_PANEL"]):
        # An application can choose the same title as the launcher.
        raise Refused("window_other_overlay")
    left, top, right, bottom = frame
    # Launcher3 can move the phone's three-button controls to either side
    # in landscape. Only game windows use the rotated display dimensions.
    edge: Literal["left", "right", "bottom"]
    if (left, right, bottom) == (0, *size) and bottom - 220 <= top < bottom:
        edge = "bottom"
    elif size == SEEKER_SIZE[::-1] and (top, bottom) == (0, size[1]):
        if left == 0 and 0 < right <= 220:
            edge = "left"
        elif right == size[0] and right - 220 <= left < right:
            edge = "right"
        else:
            raise Refused("window_taskbar_bounds")
    else:
        raise Refused("window_taskbar_bounds")
    if len(flags) != 1 or not re.search(rb"\bNOT_FOCUSABLE\b", flags[0]):
        raise Refused("window_taskbar_flags")
    check_bar_region(body, frame)
    return edge


def check_bar_region(body: bytes, frame: tuple[int, int, int, int]) -> None:
    # WindowState.dump emits a region only for custom or pending insets.
    # A custom touch region must be contained in the excluded bar strip.
    left, top, right, bottom = frame
    insets = re.findall(rb"(?m)^[ \t]*mTouchableInsets=([^\r\n]+)", body)
    regions = re.findall(rb"(?m)^[ \t]*touchable region=([^\r\n]+)", body)
    if insets or regions:
        if (
            len(insets) != 1
            or not re.fullmatch(rb"[123] mGivenInsetsPending=false", insets[0])
            or len(regions) != 1
            or len(regions[0]) > 4096
            or not re.fullmatch(
                rb"SkRegion\((?:\(\d{1,4},\d{1,4},\d{1,4},\d{1,4}\))*\)", regions[0]
            )
        ):
            raise Refused("window_taskbar_region")
        for rectangle in re.findall(rb"\(([\d,]+)\)", regions[0]):
            x1, y1, x2, y2 = map(int, rectangle.split(b","))
            if not (left <= x1 < x2 <= right and top <= y1 < y2 <= bottom):
                raise Refused("window_taskbar_region")


def verify_taskbar_owner(package: bytes, uid: bytes) -> None:
    # A matching title is insufficient. Verify both the actual Home package
    # and its user-0 system package UID before excluding the strip.
    try:
        launcher, _ = home_component()
    except Refused:
        raise Refused("window_other_overlay") from None
    if package != launcher.encode() or int(uid) >= 100000:
        raise Refused("window_other_overlay")
    verify_system_uid(launcher, uid)


def verify_system_uid(system_package: str, uid: bytes) -> None:
    # Only the resolved home component or an internal system package literal.
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9._]*", system_package):
        raise Refused("window_other_overlay")
    packages = adb(
        "shell",
        "cmd",
        "package",
        "list",
        "packages",
        "--user",
        "0",
        "-s",
        "-U",
        system_package,
        timeout=3,
    )
    if (
        b"package:" + system_package.encode() + b" uid:" + uid
        not in packages.splitlines()
    ):
        raise Refused("window_other_overlay")


def screen_decoration(name: bytes, package: bytes, body: bytes) -> bool:
    """Recognize only SystemUI's inert display cutout / rounded corner layers."""
    # Android 16 ScreenDecorations.getWindowLayoutBaseParams uses a navigation
    # bar panel even for the hardware-composited layer. Never allow the panel
    # type alone, a title prefix, or flags found in another field.
    if package != b"com.android.systemui" or not re.fullmatch(
        rb"Window\{[a-fA-F0-9]+ u0 ScreenDecor(?:HwcOverlay|Overlay(?:Bottom|Left|Right)?)\}",
        name,
    ):
        return False
    types = re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", body)
    flags = re.findall(rb"(?m)^[ \t]*fl=([^\r\n]+)", body)
    private = re.findall(rb"(?m)^[ \t]*pfl=([^\r\n]+)", body)
    if types not in ([b"NAVIGATION_BAR_PANEL"], [b"DISPLAY_OVERLAY"]):
        raise Refused("window_decoration")
    if len(flags) != 1 or not {b"NOT_FOCUSABLE", b"NOT_TOUCHABLE"}.issubset(
        re.findall(rb"\w+", flags[0])
    ):
        raise Refused("window_decoration_input")
    if len(private) != 1 or not re.search(rb"\bTRUSTED_OVERLAY\b", private[0]):
        raise Refused("window_decoration_trust")
    if not re.search(rb"\bIS_ROUNDED_CORNERS_OVERLAY\b", private[0]):
        raise Refused("window_decoration_shape")
    return True


# The publisher-signed 4.40.1 manifest names these two activities. A layered
# Playtime page may retain one base window in its own task. This exception is
# for public navigation only. The operator's video path still requires a single
# app window. Do not infer identity or ordering from a window title alone.
PLAY_COMPONENT = YUU + "/io.adjoe.sdk.internal.AdjoeActivity"
HOME_COMPONENT = YUU + "/com.dfg.anfield.activity.MainActivity"


WINDOW_OWNER = re.compile(rb"(?m)^[ \t]*mOwnerUid=(\d+) [^\r\n]*?\bpackage=([\w.]+)\b")
WINDOW_FRAME = re.compile(
    rb"(?m)^[ \t]*Frames: [^\r\n]*?\bframe=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]"
)


class PlayLayer(NamedTuple):
    uid: bytes
    task: bytes
    record: bytes
    component: bytes
    kind: bytes

    def covers(self, lower: PlayLayer) -> bool:
        if (
            self.uid != lower.uid
            or self.task != lower.task
            or lower.kind != b"BASE_APPLICATION"
        ):
            return False
        if self.kind == b"APPLICATION":
            return lower.component == self.component and lower.record == self.record
        return (
            lower.component == HOME_COMPONENT.encode() and lower.record != self.record
        )


def play_layer(name: bytes, body: bytes) -> PlayLayer | None:
    owners = WINDOW_OWNER.findall(body)
    if (
        len(owners) != 1
        or owners[0][1] != YUU.encode()
        or not re.fullmatch(rb"1[0-9]{4}", owners[0][0])
        or WINDOW_FRAME.findall(body) != [(b"0", b"0", b"1200", b"2670")]
        or re.findall(rb"(?m)^[ \t]*mDisplayId=(\d+)\b", body) != [b"0"]
        or any(
            re.findall(rb"(?m)^[ \t]*" + field + rb"=([^ \t\r\n]+)", body) != [b"true"]
            for field in (b"isVisible", b"isOnScreen", b"mHasSurface")
        )
    ):
        return None
    title = re.fullmatch(rb"Window\{([a-fA-F0-9]+) u0 ([\w.]+/[\w.$]+)\}", name)
    if not title or title[2] not in (PLAY_COMPONENT.encode(), HOME_COMPONENT.encode()):
        return None
    task = re.findall(rb"(?m)^[ \t]*mDisplayId=0 taskId=(\d+)\b", body)
    if len(task) != 1 or len(re.findall(rb"\btaskId=", body)) != 1:
        return None
    records = re.findall(rb"(?m)^[ \t]*mActivityRecord=([^\r\n]+)", body)
    if len(records) != 1:
        return None
    record = re.fullmatch(
        rb"ActivityRecord\{([a-fA-F0-9]+) u0 "
        + re.escape(title[2])
        + rb" t"
        + task[0]
        + rb"\}",
        records[0],
    )
    if not record:
        return None
    params = body.partition(b"paramsForRotation:")[0]
    kinds = re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params)
    flags = re.findall(rb"(?m)^[ \t]*fl=([^\r\n]+)", params)
    if (
        len(flags) != 1
        or len(kinds) != 1
        or re.search(
            rb"(?m)^[ \t]*(?:mParentWindow|mTouchableInsets|touchable region)=", body
        )
        or re.search(
            rb"\b(?:NOT_TOUCHABLE|NOT_TOUCH_MODAL|NOT_FOCUSABLE|WATCH_OUTSIDE_TOUCH)\b",
            flags[0],
        )
    ):
        return None
    if kinds[0] not in (b"APPLICATION", b"BASE_APPLICATION"):
        return None
    return PlayLayer(owners[0][0], task[0], record[1], title[2], kinds[0])


def play_focus(
    sections: list[bytes], focus: bytes, *, home: bool = False
) -> PlayLayer | None:
    # Validate the actual focused record before classifying a layer that
    # precedes it in the dump. A matching title alone is insufficient.
    matches = []
    for index, section in enumerate(sections):
        header, _, body = section.partition(b"\n")
        if header.rstrip() == str(index).encode() + b" " + focus + b":":
            matches.append(body)
    if len(matches) != 1:
        return None
    layer = play_layer(focus, matches[0])
    expected = HOME_COMPONENT if home else PLAY_COMPONENT
    return layer if layer and layer.component == expected.encode() else None


def check_cover_bar(name: bytes, body: bytes, frame: tuple[int, int, int, int]) -> None:
    left, top, right, bottom = frame
    # Require the exact SystemUI edge type in the current layout.
    params = body.partition(b"paramsForRotation:")[0]
    kinds = re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params)
    flags = re.findall(rb"(?m)^[ \t]*fl=([^\r\n]+)", params)
    if (
        len(flags) != 1
        or not re.search(rb"\bNOT_FOCUSABLE\b", flags[0])
        or (left, right) != (0, SEEKER_SIZE[0])
        or not (
            (
                re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 StatusBar\}", name)
                and kinds == [b"STATUS_BAR"]
                and top == 0
                and 0 < bottom <= 180
            )
            or (
                re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 NavigationBar0\}", name)
                and kinds == [b"NAVIGATION_BAR"]
                and 2450 <= top < bottom == SEEKER_SIZE[1]
            )
        )
    ):
        raise Refused(OFF_SCREEN)
    check_bar_region(body, (left, top, right, bottom))


def visible_surface(
    focus: bytes,
    touch: tuple[int, ...],
    verified: dict[str, tuple[bytes, bytes]],
    *,
    play_base: list[bytes] | None = None,
    layers: list[PlayLayer] | None = None,
    cover: bool = False,
) -> tuple[str, bytes, bytes] | None:
    """Check WindowManager's visible surfaces, not just the focused activity."""
    dump = adb("shell", "dumpsys", "window", "windows", timeout=3)
    if len(dump) > 4_000_000:
        raise Refused("window_list")
    sections = re.split(rb"(?m)^[ \t]*Window #", dump)[1:]
    if not sections or len(sections) > 300:
        raise Refused("window_list")
    found = False
    seen: set[str] = set()
    hidden: dict[bytes, bytes] = {}
    front = play_focus(sections, focus) if play_base is not None else None
    if layers is not None:
        target = front or play_focus(sections, focus, home=True)
        if target is None:
            raise Refused("Cannot verify Playtime task.")
        layers[:] = [target]
    if play_base is not None:
        play_base.clear()
    top_edge, bottom_edge = 0, SEEKER_SIZE[1]
    for index, section in enumerate(sections):
        header, _, body = section.partition(b"\n")
        prefix = str(index).encode() + b" "
        if not header.startswith(prefix) or not header.rstrip().endswith(b"}:"):
            raise Refused("window_header")
        name = header[len(prefix) :].rstrip()[:-1]
        on_screen = re.findall(rb"(?m)^[ \t]*isOnScreen=([^\r\n]+)", body)
        visible = re.findall(rb"(?m)^[ \t]*isVisible=([^\r\n]+)", body)
        if on_screen == visible == [b"false"] and name != focus:
            continue
        owners = WINDOW_OWNER.findall(body)
        frames = WINDOW_FRAME.findall(body)
        if len(owners) != 1:
            raise Refused("window_owner")
        if len(frames) != 1:
            raise Refused("window_frame")
        if re.findall(rb"(?m)^[ \t]*mDisplayId=(\d+)\b", body) != [b"0"]:
            raise Refused("window_display")
        if any(value not in ([b"true"], [b"false"]) for value in (on_screen, visible)):
            raise Refused("window_visibility")
        blocked = "window_other_overlay"
        if front is not None:
            # Only relative order on the exact Playtime page. No distinction
            # between the keyboard, other apps, private dialogs or unknown owners.
            blocked = "window_play_background" if found else "window_play_covered"
        inset = (
            front is not None
            and not found
            and name != focus
            and on_screen == [b"true"]
            and visible == [b"false"]
        )
        if not inset and (on_screen != [b"true"] or visible != [b"true"]):
            raise Refused("window_visibility" if name == focus else blocked)
        if not re.search(rb"(?m)^[ \t]*mHasSurface=true\b", body):
            raise Refused("window_surface")
        uid, package = owners[0]
        left, top, right, bottom = map(int, frames[0])
        if inset:
            # Android 16 can leave a hidden system inset on-screen. Share the
            # game parser, but never treat a side edge as a portrait bar.
            import seeker_play

            try:
                bar = seeker_play.parse_hidden_bar(
                    name, body, package, uid, (left, top, right, bottom), SEEKER_SIZE
                )
            except seeker_play.Blocked:
                raise Refused(blocked) from None
            if (
                bar.kind in hidden
                or name.partition(b" ")[0] == focus.partition(b" ")[0]
                or re.findall(rb"(?m)^[ \t]*mHasSurface=(\S+)", body) != [b"true"]
                or (left, right) != (0, SEEKER_SIZE[0])
            ):
                raise Refused(blocked)
            hidden[bar.kind] = b"\0".join((name, package, uid, bar.kind, *frames[0]))
            if not name.endswith(b" u0 Taskbar}"):
                if "systemui" not in verified:
                    return "systemui", package, uid
                if verified["systemui"] != (package, uid):
                    raise Refused(blocked)
                seen.add("systemui")
                if bar.kind == b"STATUS_BAR":
                    top_edge = max(top_edge, bottom)
                else:
                    bottom_edge = min(bottom_edge, top)
                continue
            # Taskbar also needs the ordinary Home, layout and region checks.
        if cover and name == focus:
            if (
                found
                or not re.fullmatch(
                    rb"Window\{[a-fA-F0-9]+ u0 NotificationShade\}", name
                )
                or package != b"com.android.systemui"
                or int(uid) >= 100000
                or (left, top, right, bottom) != (0, 0, *SEEKER_SIZE)
                or re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", body)
                != [b"NOTIFICATION_SHADE"]
                or re.findall(rb"(?m)^[ \t]*mHasSurface=(\S+)", body) != [b"true"]
                or re.search(
                    rb"(?m)^[ \t]*(?:mParentWindow|mActivityRecord|mAnimatingExit)=",
                    body,
                )
            ):
                raise Refused(OFF_SCREEN)
            if "systemui" not in verified:
                return "systemui", package, uid
            if verified["systemui"] != (package, uid):
                raise Refused(OFF_SCREEN)
            seen.add("systemui")
            found = True
            continue
        if name == focus:
            if found or name.split(b" ", 2)[-1].partition(b"/")[0] != package:
                raise Refused("window_identity")
            if (
                left != 0
                or right != SEEKER_SIZE[0]
                or not 0 <= top <= 180
                or not 2450 <= bottom <= SEEKER_SIZE[1]
            ):
                raise Refused("window_bounds")
            found = True
        elif found and play_base is not None and package == YUU.encode():
            candidate = play_layer(name, body)
            if (
                front is None
                or candidate is None
                or not front.covers(candidate)
                or play_base
                or name.partition(b" ")[0] == focus.partition(b" ")[0]
            ):
                raise Refused(blocked)
            play_base.append(b"\0".join((name, *front, *candidate)))
            if layers is not None:
                layers.append(candidate)
            continue
        elif found and b"ty=WALLPAPER" in body and b"NOT_TOUCHABLE" in body:
            # WindowManager reports windows top-to-bottom. Wallpaper can be
            # visible behind the launcher but cannot receive a gesture.
            if cover:
                # Only an inert, actual wallpaper behind the system shade.
                params = body.partition(b"paramsForRotation:")[0]
                flags = re.findall(rb"(?m)^[ \t]*fl=([^\r\n]+)", params)
                if (
                    re.findall(rb"(?m)^[ \t]*mAttrs=\{[^\r\n]*?\bty=(\w+)\b", params)
                    != [b"WALLPAPER"]
                    or len(flags) != 1
                    or not {b"NOT_TOUCHABLE", b"NOT_FOCUSABLE"}.issubset(
                        re.findall(rb"\w+", flags[0])
                    )
                ):
                    raise Refused(OFF_SCREEN)
            continue
        elif re.fullmatch(rb"Window\{[a-fA-F0-9]+ u0 Taskbar\}", name):
            if "taskbar" not in verified:
                return "taskbar", package, uid
            if "taskbar" in seen or verified["taskbar"] != (package, uid):
                raise Refused(blocked)
            check_taskbar(body, (left, top, right, bottom))
            seen.add("taskbar")
            bottom_edge = min(bottom_edge, top)
            continue
        elif package in (b"com.android.systemui", b"android") and int(uid) < 100000:
            if cover:
                if package != b"com.android.systemui":
                    raise Refused(OFF_SCREEN)
                if "systemui" not in verified:
                    return "systemui", package, uid
                if verified["systemui"] != (package, uid):
                    raise Refused(OFF_SCREEN)
                if screen_decoration(name, package, body):
                    continue
                check_cover_bar(name, body, (left, top, right, bottom))
                continue
            if re.search(rb"\bty=STATUS_BAR\b", body) and 0 <= top < bottom <= 180:
                top_edge = max(top_edge, bottom)
            elif (
                re.search(rb"\bty=NAVIGATION_BAR\b", body)
                and 2450 <= top < bottom <= SEEKER_SIZE[1]
            ):
                bottom_edge = min(bottom_edge, top)
            elif screen_decoration(name, package, body):
                continue
            elif re.search(rb"\bty=(?:STATUS_BAR|NAVIGATION_BAR)\b", body):
                raise Refused("window_system_bar")
            elif re.search(rb"\bty=NOTIFICATION_SHADE\b", body):
                raise Refused("window_shade")
            elif re.search(rb"\bty=NAVIGATION_BAR_PANEL\b", body):
                raise Refused("window_panel")
            elif re.search(rb"\bty=DISPLAY_OVERLAY\b", body):
                raise Refused("window_system_overlay")
            else:
                raise Refused(blocked)
            continue
        else:
            raise Refused(blocked)
        top_edge = max(top_edge, top)
        bottom_edge = min(bottom_edge, bottom)
    if verified.keys() != seen:
        raise Refused("window_other_overlay")
    if not found:
        raise Refused("window_identity")
    if any(not top_edge <= y < bottom_edge for y in touch[1:4:2]):
        raise Refused("window_system_bar")
    if hidden and play_base is not None and front is not None:
        # Bind every reserved strip to the checked public page. This also
        # requires both tab controls and denies generic gestures.
        play_base[:] = [b"\0".join((*front, *play_base, *hidden.values()))]
    return None


# Retain the native window token only in memory to catch activity replacement
# even when the new activity has the same package and class.
Surface = tuple[str, bytes]


def keyguard_showing(*, require_cover: bool = False) -> bool | None:
    policy = adb("shell", "dumpsys", "window", "policy", timeout=3)
    if require_cover and any(
        re.findall(rb"(?m)^[ \t]*" + field + rb"=([^\r\n]+)", policy) != [value]
        for field, value in (
            (b"occluded", b"false"),
            (b"dreaming", b"false"),
            (b"currentUser", b"0"),
            (b"screenState", b"SCREEN_STATE_ON"),
            (b"enabled", b"true"),
        )
    ):
        return None
    flags = [
        re.findall(rb"(?m)^[ \t]*" + field + rb"=([^\r\n]+)", policy)
        for field in (b"showing", b"inputRestricted")
    ]
    if flags == [[b"false"], [b"false"]]:
        return False
    return True if flags == [[b"true"], [b"true"]] else None


def unlocked_focus() -> Surface:
    """Never use key events to unlock, change settings or guess at ambiguous focus."""
    verify_seeker()
    if keyguard_showing() is not False:
        raise Refused(LOCKED)
    displays = adb("shell", "dumpsys", "window", "displays", timeout=3)
    focus = re.findall(rb"(?m)^[ \t]*mCurrentFocus=([^\r\n]+)", displays)
    if (
        len(focus) != 1
        or not re.fullmatch(
            rb"Window\{[a-fA-F0-9]+ u0 [\w.]+/[\w.$]+\}[ \t]*", focus[0]
        )
        or re.findall(rb"\bcur=([0-9]+x[0-9]+)\b", displays) != [b"1200x2670"]
    ):
        raise Refused(LOCKED)
    return focused_component(displays), focus[0].strip()


def verify_edge_owner(
    candidate: tuple[str, bytes, bytes], verified: dict[str, tuple[bytes, bytes]]
) -> None:
    role, owner, uid = candidate
    if role in verified:
        raise Refused("window_other_overlay")
    if role == "taskbar":
        verify_taskbar_owner(owner, uid)
    elif role == "systemui" and owner == b"com.android.systemui":
        verify_system_uid("com.android.systemui", uid)
    else:
        raise Refused("window_other_overlay")
    verified[role] = (owner, uid)


def unlocked_window(
    touch: tuple[int, ...] = (),
    *,
    purpose: Literal["gesture", "agent", "recheck", "operator", "launch"] = "gesture",
    layers: list[PlayLayer] | None = None,
) -> Surface:
    surface = unlocked_focus()
    window, identity = surface
    package = window.partition("/")[0]
    sign_in = bool(
        re.search(
            r"auth|credential|signin|login|password|account|otp", window, re.IGNORECASE
        )
    )
    if package != YUU:
        if purpose not in ("operator", "launch"):
            raise Refused(OFF_SCREEN)
        permitted = package == STORE or (
            purpose == "launch" and package == "com.android.settings"
        )
        if not permitted and (not physical_home(window) or unlocked_focus() != surface):
            raise Refused(OFF_SCREEN)
    play_base: list[bytes] | None = (
        [] if purpose in ("agent", "recheck") and window == PLAY_COMPONENT else None
    )
    try:
        verified: dict[str, tuple[bytes, bytes]] = {}
        while candidate := visible_surface(
            identity, touch, verified, play_base=play_base, layers=layers
        ):
            # At most two lookups. Re-read the stack after each one before
            # any navigation, input or capture.
            verify_edge_owner(candidate, verified)
            if unlocked_focus() != surface:
                raise Refused(OFF_SCREEN)
    except Refused as exc:
        # Unverified overlays are indistinguishable regardless of the yuu
        # activity behind them. Only report structural errors on stable yuu.
        if str(exc).startswith("window_") and (
            package != YUU or unlocked_focus() != surface
        ):
            raise Refused(OFF_SCREEN) from None
        raise
    if purpose == "agent" and sign_in:
        raise Refused("Sign-in window. Use private mode.")
    if play_base:
        # Bind the in-memory surface to both native window tokens. No IDs are
        # ever returned to the agent.
        return window, identity + b"\0" + play_base[0]
    return surface


def require_operator_screen() -> Surface:
    """Permit private viewing of the approved phone surfaces only."""
    return unlocked_window(purpose="operator")


def require_phone_launch() -> None:
    # A fixed app launch is the only allowed operation in Developer options.
    unlocked_window(purpose="launch")


def require_yuu_window(touch: tuple[int, ...] = ()) -> Surface:
    return unlocked_window(touch, purpose="agent")


def installed(package: str) -> bool:
    # pm path returns exit 1 for an absent package on some Android releases.
    output = adb("shell", "pm", "list", "packages", package)
    return f"package:{package}".encode() in output.splitlines()


def yuu_status() -> dict[str, bool]:
    try:
        return {"yuu": installed(YUU)}
    except (Refused, subprocess.TimeoutExpired):
        # Called after authorization. A failed read during startup or package
        # processing cannot tell us whether the app is present.
        return {"pending": True}


def install_yuu_apk() -> dict[str, bool]:
    if PHYSICAL:
        raise Refused("Use Google Play directly on the Seeker.")
    # Called only under the device lock after private and setup checks, or by
    # the current authenticated browser operator. There are no caller inputs.
    global download
    # Both sidecars hold the same session lock. Record the attempt on the PVC
    # before ADB runs so even a restart or a different caller cannot replay a
    # commit while the guest may still be completing it.
    guard = STATE / "yuu-installing"
    try:
        guarded = time.time() - guard.stat().st_mtime < INSTALL_GUARD_SECONDS
    except FileNotFoundError:
        guarded = False
    except OSError:
        raise Refused("Could not check the last yuu install.") from None
    if guarded:
        if download and not download.worker.is_alive():
            download.directory.cleanup()
            download = None
        if yuu_status().get("yuu"):
            return {"yuu": True}
        return {"pending": True}
    if download and download.worker.is_alive():
        return {"downloading": True}
    if installed(YUU):
        if download:
            download.directory.cleanup()
            download = None
        return {"yuu": True}
    if download is None:
        abis = adb("shell", "getprop", "ro.product.cpu.abilist").strip().split(b",")
        if b"arm64-v8a" not in abis:
            raise Refused("This device does not advertise ARM64 support.")
        download = yuu_apk.Download()
        return {"downloading": True}
    ready, download = download, None
    try:
        if len(ready.files) != len(yuu_apk.PARTS):
            raise Refused("Could not verify the yuu package download.")
        for path, (_, _, digest) in zip(ready.files, yuu_apk.PARTS):
            yuu_apk.verify(path, digest)
        # ADB's default is to replace an installed package. -R refuses it.
        guard.touch(mode=0o600)
        try:
            reply = adb("install-multiple", "-R", *map(str, ready.files))
        except subprocess.TimeoutExpired:
            # Android can finish long after the ADB client exits. From now on
            # the caller may check the package, never resubmit this operation.
            return {"pending": True}
        if b"Success" not in reply.splitlines():
            raise Refused("Android did not confirm the yuu installation.")
        if not yuu_status().get("yuu"):
            # A successful commit can precede package visibility. Use the
            # same read-only confirmation path for absence and failed queries.
            return {"pending": True}
        guard.unlink()
        return {"yuu": True}
    except OSError:
        raise Refused("Could not verify the yuu package files.") from None
    finally:
        ready.directory.cleanup()


class YuuNotResponding(Refused):
    """A system dialog must never count as a usable yuu activity."""


class NoFocusedWindow(Refused):
    """Android explicitly reports a single null focus, as it does at idle."""


def focused_component(data: bytes) -> str:
    if re.search(
        rb"(?m)^[ \t]*mCurrentFocus=Window\{[a-fA-F0-9]+ u\d+ "
        rb"Application Not Responding: " + re.escape(YUU.encode()) + rb"\}[ \t]*\r?$",
        data,
    ):
        raise YuuNotResponding(
            "yuu is not responding. Check the private operator page."
        )
    focus = re.search(rb"mCurrentFocus=Window\{[^\n]*? u\d+ ([\w.]+)/([\w.$]+)", data)
    if not focus:
        if re.findall(rb"(?m)^[ \t]*mCurrentFocus=([^\r\n]*)", data) == [b"null"]:
            raise NoFocusedWindow("Cannot verify the foreground window.")
        raise Refused("Cannot verify the foreground window.")
    return "/".join(group.decode("ascii") for group in focus.groups())


def foreground() -> str:
    return focused_component(adb("shell", "dumpsys", "window", "displays"))


def metric(*args: str) -> bytes | None:
    # Keep the nine optional probes within the same 18s device-lock budget.
    try:
        return adb("shell", *args, timeout=2)
    except (Refused, subprocess.TimeoutExpired):
        return None


def display_asleep() -> bool | None:
    power = metric("dumpsys", "power") or b""
    # Android 16 QPR2 also prints numeric mWakefulness per power group.
    # Require the text summary to agree with the highest wakefulness group
    # in PowerManagerService.recalculateGlobalWakefulnessLocked() order.
    summary, header, groups = power.replace(b"\r\n", b"\n").partition(
        b"\nPower Group User Activity:\n"
    )
    field = rb"(?m)^[ \t]*mWakefulness=([^\r\n]*)"
    states = re.findall(field, summary)
    if header:
        prefix, *reports = re.split(rb"(?m)^[ \t]*groupId: \d+[ \t]*$", groups)
        if prefix.strip() or not reports:
            return None
        priority = {b"1": b"Awake", b"2": b"Dreaming", b"3": b"Dozing", b"0": b"Asleep"}
        modes = set()
        for report in reports:
            values = re.findall(field, report)
            if len(values) != 1 or values[0] not in priority:
                return None
            modes.add(values[0])
        if states != [next(name for key, name in priority.items() if key in modes)]:
            return None
    if states in ([b"Asleep"], [b"Dozing"]):
        return True
    return False if states == [b"Awake"] else None


def yuu_usage_mode() -> str | None:
    # AppOps can include package and UID overrides plus private usage timestamps.
    data = metric("cmd", "appops", "get", "--user", "0", YUU, "GET_USAGE_STATS")
    if data and data.strip() == b"No operations.\nDefault mode: default":
        return "default"
    modes = set(
        re.findall(
            rb"(?m)^[ \t]*(?:Uid mode: )?GET_USAGE_STATS: ([^;\r\n]+)(?:;|$)",
            data or b"",
        )
    )
    if len(modes) != 1:
        return None
    mode = modes.pop()
    return (
        mode.decode("ascii")
        if mode in (b"allow", b"ignore", b"deny", b"default", b"foreground")
        else None
    )


def yuu_installer() -> str | None:
    # pm filters by substring. Match only the exact package and omit unknown names.
    data = metric("pm", "list", "packages", "-i", "--user", "0", YUU)
    matches = re.findall(
        rb"(?m)^package:"
        + re.escape(YUU.encode())
        + rb"[ \t]+installer=([^ \t\r\n]+)$",
        data or b"",
    )
    if len(matches) != 1:
        return None
    return {
        STORE.encode(): "play",
        b"com.android.shell": "shell",
        b"null": "unrecorded",
    }.get(matches[0])


def phone_health() -> dict[str, Any]:
    """Only fixed, non-personal metrics. Never return dumps, PIDs or descriptions."""
    try:
        display = metric("dumpsys", "window", "displays") or b""
        in_front = focused_component(display).partition("/")[0] == YUU
        dialog = False
    except YuuNotResponding:
        in_front, dialog = None, True
    except Refused:
        # No focused window is normal during an activity transition.
        in_front, dialog = None, None
    exits = metric("dumpsys", "activity", "exit-info", YUU)
    reasons = {
        1: "self",
        2: "signal",
        3: "low_memory",
        4: "crash",
        5: "native_crash",
        6: "anr",
        7: "initialization_failed",
        10: "user_requested",
    }
    recent = re.findall(
        rb"(?m)^[ \t]*process=" + re.escape(YUU.encode()) + rb" reason=(\d{1,2}) ",
        exits or b"",
    )
    memory = metric("cat", "/proc/meminfo")
    available = re.search(rb"(?m)^MemAvailable:\s+(\d{1,10}) kB$", memory or b"")
    # Some release builds restrict access to pressure stall information.
    # Report missing data explicitly. Absence does not mean zero pressure.
    resources = ("cpu", "io", "memory")
    raw = metric("cat", *(f"/proc/pressure/{key}" for key in resources))
    values = re.findall(rb"(?m)^some avg10=(\d{1,3}\.\d{2}) ", raw or b"")
    pressure = None
    if len(values) == len(resources) and all(float(v) <= 100 for v in values):
        pressure = dict(zip(resources, map(float, values)))
    # Play builds may deny PSI. Keep uptime and one-minute load independent
    # so a missing counter never obscures the other diagnostics.
    uptime = re.fullmatch(
        rb"(\d{1,10})\.\d{2} \d{1,12}\.\d{2}\n?", metric("cat", "/proc/uptime") or b""
    )
    load = re.fullmatch(
        rb"(\d{1,6}\.\d{2}) \d{1,6}\.\d{2} \d{1,6}\.\d{2} \d+/\d+ \d+\n?",
        metric("cat", "/proc/loadavg") or b"",
    )
    return {
        "yuu_foreground": in_front,
        "yuu_anr_dialog": dialog,
        "uptime_s": int(uptime[1]) if uptime else None,
        "load_1m": float(load[1]) if load else None,
        "yuu_recent_exits": (
            [reasons.get(int(n), "other") for n in recent[:3]]
            if exits is not None
            else None
        ),
        "available_mib": int(available[1]) // 1024 if available else None,
        "pressure_10s_pct": pressure,
        "display_asleep": display_asleep(),
        "yuu_usage_mode": yuu_usage_mode(),
        "yuu_installer": yuu_installer(),
    }


def read_hierarchy() -> ET.Element:
    # A PTY keeps the hierarchy off guest storage. Only return bounded fields.
    data = adb("shell", "-tt", "uiautomator", "dump", "/dev/tty")
    start = data.find(b"<hierarchy")
    end = data.rfind(b"</hierarchy>")
    if start < 0 or end < start or len(data) > 2_000_000 or b"<!" in data:
        raise Refused("Could not read the UI hierarchy.")
    return ET.fromstring(data[start : end + len(b"</hierarchy>")])


def hierarchy() -> ET.Element:
    root = read_hierarchy()
    # For the handset, reject a mixed tree before interpreting *any* field.
    if PHYSICAL and any(n.get("package") != YUU for n in root.iter("node")):
        raise Refused("window_mixed_ui")
    for node in root.iter("node"):
        if node.get("password") == "true":
            raise Refused("Password field visible. Use private mode.")
    return root


def ui() -> list[dict[str, str]]:
    elements: list[dict[str, str]] = []
    for node in hierarchy().iter("node"):
        # Playtime opens support in Chrome with per-user URL parameters.
        if node.get("resource-id") == "com.android.chrome:id/url_bar":
            continue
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


# The phone may hold unrelated data even when dedicated to testing. The agent
# only receives public navigation labels and never any account/card values,
# arbitrary app names, URL parameters, user-entered text or pixels.
PLAY_TILE = YUU + ":id/serviceNameTextView"
PLAY_TABS = {"simple-tab-0": "應用程式", "simple-tab-1": "進行中"}
PLAY_LABELS = {
    "主頁",
    "yuu 玩樂",
    "Playtime",
    "noCampaignsImage",
    "準備好賺取了嗎？",
    "打開目錄",
    "返回",
    "關閉",
    "Close",
    *PLAY_TABS.values(),
}
PRIVATE_UI = re.compile(
    r"password|passcode|sign[ _-]?in|log[ _-]?in|verification code|one.time|"
    r"(?:^|[^a-z])(?:otp|pin)(?:$|[^a-z])|credential|密碼|驗證碼|验证码|登入|登录|一次性密",
    re.IGNORECASE,
)


def play_label(value: str) -> str:
    if value.startswith("目前沒有符合您玩的遊戲"):
        return "目前沒有符合您玩的遊戲"
    return value if value in PLAY_LABELS else ""


def _checked_navigation(
    *,
    layers: list[PlayLayer] | None = None,
    expected_page: tuple[int, str] | None = None,
) -> tuple[Surface, list[dict[str, str]], ET.Element]:
    """Keep the tree local. Check ownership and private fields before classification."""
    before: list[PlayLayer] | None = [] if layers is not None else None
    window = (
        unlocked_window(purpose="agent", layers=before)
        if before is not None
        else require_yuu_window()
    )
    if expected_page is not None and (
        not before or (_play_task_id(before[0]), window[0]) != expected_page
    ):
        raise Refused("Cannot verify the foreground window.")
    try:
        tree = hierarchy()
        controls = navigation_controls(tree)
    finally:
        # A newly obscured or replaced window invalidates errors from the
        # hierarchy too. Never reveal a sign-in hint through an obstruction.
        if (
            unlocked_window(purpose="recheck", layers=layers) != window
            or before != layers
        ):
            raise Refused("Cannot verify the foreground window.") from None
    return window, controls, tree


def phone_navigation(
    *,
    layers: list[PlayLayer] | None = None,
    expected_page: tuple[int, str] | None = None,
) -> tuple[Surface, list[dict[str, str]]]:
    window, controls, _ = _checked_navigation(
        layers=layers, expected_page=expected_page
    )
    if b"\0" in window[1]:
        if not on_play_tab(controls) or any(
            sum(it["resource-id"] == rid for it in controls) != 1 for rid in PLAY_TABS
        ):
            raise Refused("Cannot verify the yuu Play tab.")
        controls = [it for it in controls if it["text"] != "item"]
    return window, controls


def _node_bounds(node: ET.Element) -> tuple[int, int, int, int] | None:
    match = re.fullmatch(
        r"\[(\d{1,4}),(\d{1,4})\]\[(\d{1,4}),(\d{1,4})\]", node.get("bounds", "")
    )
    if not match:
        return None
    left, top, right, bottom = map(int, match.groups())
    if not (
        0 <= left < right <= SEEKER_SIZE[0] and 0 <= top < bottom <= SEEKER_SIZE[1]
    ):
        return None
    return left, top, right, bottom


def navigation_controls(tree: ET.Element) -> list[dict[str, str]]:
    if tree.get("rotation") != "0":
        raise Refused(LOCKED)
    controls: list[dict[str, str]] = []
    for node in tree.iter("node"):
        text, desc, rid = (
            node.get(field, "") for field in ("text", "content-desc", "resource-id")
        )
        if PRIVATE_UI.search(f"{text} {desc} {rid}"):
            raise Refused("Sign-in window. Use private mode.")
        label, detail = play_label(text), play_label(desc)
        clickable = node.get("clickable") == "true"
        # Preserve evidence of other visible controls without returning any
        # of their content. This cannot establish that a game is available.
        if not (label or detail or (clickable and (text or desc))):
            continue
        if _node_bounds(node) is None:
            continue
        if len(controls) >= 149:
            raise Refused("Too many visible items to verify.")
        controls.append(
            {
                "text": label if (label or detail) else "item",
                "content-desc": detail,
                "package": YUU,
                "resource-id": rid if rid in PLAY_TABS or rid == PLAY_TILE else "",
                "bounds": node.attrib["bounds"],
                "clickable": "true" if clickable else "false",
                "enabled": "true" if node.get("enabled") == "true" else "false",
            }
        )
    return controls


def labelled(item: dict[str, str], text: str) -> bool:
    return text in (item["text"], item["content-desc"])


def on_play_tab(items: list[dict[str, str]]) -> bool:
    home = any(labelled(item, "主頁") for item in items) and any(
        item["resource-id"] == PLAY_TILE and labelled(item, "yuu 玩樂")
        for item in items
    )
    play = any(labelled(item, "Playtime") for item in items) and all(
        any(item["resource-id"] == rid and labelled(item, text) for item in items)
        for rid, text in PLAY_TABS.items()
    )
    if home == play:
        raise Refused("Cannot verify the yuu Play tab.")
    return play


def verify_play_target(items: list[dict[str, str]], args: list[Any]) -> None:
    play = on_play_tab(items)
    allowed = PLAY_TABS if play else {PLAY_TILE: "yuu 玩樂"}
    for rid, text in allowed.items():
        matches = [
            it for it in items if it["resource-id"] == rid and labelled(it, text)
        ]
        if len(matches) != 1 or matches[0]["enabled"] != "true":
            continue
        if play and matches[0]["clickable"] != "true":
            continue
        left, top, right, bottom = map(int, re.findall(r"\d+", matches[0]["bounds"]))
        if (right - left, bottom - top) == SEEKER_SIZE:
            continue
        if args == [(left + right) // 2, (top + bottom) // 2]:
            return
    raise Refused("Verify the visible yuu Play control before tapping.")


# The caller cannot supply a path, payload, Android command or time value.
# The same digest is checked in the controller and on USB before starting ART.
DISPLAY_DEX = Path(__file__).with_name("SeekerDisplay.dex")
DISPLAY_DIGEST = "977e1a9e93faa63ec3eec4a6ae7bbb4ea8f71c2a71713143741903f4e9c8a417"
GAME_DEX = Path(__file__).with_name("SeekerGame.dex")
GAME_DIGEST = "81fcc99306bd1127c7993abf474f8b24434cadec5c79e09b851fa0b3ada9155b"
HELPER_COMMAND = r"""
set -eu
umask 077
dir=$(mktemp -d /data/local/tmp/yuu-screen.XXXXXXXX)
trap 'rm -f -- "$dir/display.dex" && rmdir -- "$dir"' EXIT
trap 'exit 1' HUP INT TERM
dd bs=1 count=@size@ of="$dir/display.dex" 2>/dev/null
chmod 400 "$dir/display.dex"
sum=$(sha256sum "$dir/display.dex")
[ "${sum%% *}" = "@digest@" ]
CLASSPATH="$dir/display.dex" timeout 15 app_process /system/bin homelab.android.@class@
"""
DISPLAY_COMMAND = HELPER_COMMAND.replace("@digest@", DISPLAY_DIGEST).replace(
    "@class@", "SeekerDisplay"
)
GAME_COMMAND = HELPER_COMMAND.replace("@digest@", GAME_DIGEST).replace(
    "@class@", "SeekerGame"
)


class PlayTab(NamedTuple):
    resource: str
    label: str
    bounds: tuple[int, int, int, int]
    label_bounds: tuple[int, int, int, int]
    selected: bool
    identity: bytes


class GameSurface(NamedTuple):
    window: Surface
    task: int
    over_home: bool
    tabs: tuple[PlayTab, ...]
    title: bytes | None


class GameLaunch(NamedTuple):
    position: int
    until: float
    epoch: int
    digest: bytes


def _release_game(
    command: str, payload: bytes, surface: GameSurface, launch: GameLaunch
) -> bytes:
    """Release exactly one start only after the game's metadata is verified."""
    with subprocess.Popen(
        [*adb_prefix(), "shell", "-T", command],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    ) as proc:
        try:
            if (
                proc.stdin is None
                or proc.stdout is None
                or proc.stdin.write(payload) != len(payload)
                or not select.select([proc.stdout], [], [], display_timeout(10))[0]
                or proc.stdout.read(1) != b"V"
                or _play_surface() != surface
                or STATE.stat().st_mtime_ns != launch.epoch
            ):
                raise Refused(GAME_UNAVAILABLE)
            remaining_ms = int((launch.until - time.monotonic()) * 1000)
            if not 0 < remaining_ms <= 60000:
                raise Refused(GAME_UNAVAILABLE)
            output, _ = proc.communicate(
                input=struct.pack(">Bi", 1, remaining_ms), timeout=display_timeout(5)
            )
            if proc.returncode or output != b"S":
                raise Refused(GAME_UNAVAILABLE)
            return output
        finally:
            if proc.poll() is None:
                # EOF before release cannot start a game. The remote trap
                # removes this invocation's temporary DEX on exit.
                if proc.stdin is not None:
                    proc.stdin.close()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()


def _game_request(
    *,
    surface: GameSurface | None = None,
    launch: GameLaunch | None = None,
    count_task: int | None = None,
) -> bytes:
    """Fixed modes of the verified on-device helper. No package input."""
    error = "Game check unavailable."
    # During startup TrustManager assumes a missing lock-state record is locked.
    if (
        not PHYSICAL
        or adb("shell", "getprop", "ro.build.version.release", timeout=2).strip()
        != b"16"
        or adb("shell", "getprop", "sys.boot_completed", timeout=2).strip() != b"1"
    ):
        raise Refused(error)
    try:
        payload = GAME_DEX.read_bytes()
        if hashlib.sha256(payload).hexdigest() != GAME_DIGEST:
            raise Refused(error)
        command = GAME_COMMAND.replace("@size@", str(len(payload)))
        if count_task is not None:
            if surface is not None or launch is not None or not 0 < count_task < 2**31:
                raise Refused(error)
            command = command.rstrip() + " --count"
            payload += struct.pack(">i", count_task)
        if surface is not None:
            # The pinned DEX reads a fixed-size binary request after its last
            # byte. Neither package names nor arguments enter the shell.
            command = command.rstrip() + (" --start" if launch else " --installed")
            if surface.over_home:
                command += "-home"
            payload += struct.pack(">i", surface.task)
        if launch is not None:
            if (
                surface is None
                or time.monotonic() >= launch.until
                or STATE.stat().st_mtime_ns != launch.epoch
            ):
                raise Refused(error)
            payload += bytes([launch.position]) + launch.digest
            return _release_game(command, payload, surface, launch)
        result = subprocess.run(
            [*adb_prefix(), "shell", "-T", command],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=display_timeout(20),
        )
    except subprocess.TimeoutExpired:
        if surface is not None and launch is None:
            raise Refused("Playtime verification timed out.") from None
        raise Refused(error) from None
    except OSError:
        raise Refused(error) from None
    if result.returncode or len(result.stdout) > 16384:
        raise Refused(error)
    return result.stdout


def recent_game() -> dict[str, str]:
    """Only one recent Play game. No package argument or access to app content."""
    error = "Game check unavailable."
    data = _game_request()
    if len(data) > 171:
        raise Refused(error)
    if data in (b"none\n", b"ambiguous\n", b"unavailable\n", b"device_locked\n"):
        return {"state": data[:-1].decode("ascii")}
    match = re.fullmatch(rb"candidate ([A-Za-z]\w*(?:\.[A-Za-z]\w*)+)\n", data)
    if not match:
        raise Refused(error)
    name = match[1].decode("ascii")
    if (
        name in (YUU, STORE)
        or name.startswith(("android.", "com.android.", "com.google.android.gms."))
        or name == "com.google.android.gms"
    ):
        raise Refused(error)
    return {"state": "candidate", "package": name}


class InstalledGame(NamedTuple):
    uid: int
    installed_ms: int
    activity: str


class GameChoice(NamedTuple):
    ref: str
    until: float
    epoch: int
    surface: GameSurface
    games: dict[str, InstalledGame]


# Only in the authenticated controller, never on disk. A selection cannot
# outlive intervening commands, changes of Playtime window or a private session.
_choice: GameChoice | None = None
GAME_UNAVAILABLE = "Game check unavailable."


def _play_task_id(layer: PlayLayer, *, selection: bool = False) -> int:
    if not re.fullmatch(rb"[1-9][0-9]{0,9}", layer.task) or int(layer.task) >= 2**31:
        if selection:
            raise Refused("Cannot verify Playtime task.")
        raise Refused(GAME_UNAVAILABLE)
    return int(layer.task)


def _count_context() -> tuple[Surface, PlayLayer]:
    # WindowManager metadata only. Do not query or classify any covering
    # window, inspect a hierarchy, or authorize navigation from this context.
    focus = unlocked_focus()
    if focus[0] != PLAY_COMPONENT:
        raise Refused(GAME_UNAVAILABLE)
    dump = adb("shell", "dumpsys", "window", "windows", timeout=3)
    if len(dump) > 4_000_000:
        raise Refused(GAME_UNAVAILABLE)
    sections = re.split(rb"(?m)^[ \t]*Window #", dump)[1:]
    layer = play_focus(sections, focus[1]) if 0 < len(sections) <= 300 else None
    if layer is None or unlocked_focus() != focus:
        raise Refused(GAME_UNAVAILABLE)
    return focus, layer


def game_count() -> dict[str, int | str]:
    """Reconcile a played game with a singleton without issuing a selection."""
    budget = _display_deadline.set(time.monotonic() + 30)
    try:
        context = _count_context()
        data = _game_request(count_task=_play_task_id(context[1]))
        if _count_context() != context:
            raise Refused(GAME_UNAVAILABLE)
    finally:
        _display_deadline.reset(budget)
    match = re.fullmatch(rb"count (0|[2-9]|[12][0-9]|3[0-2])\n", data)
    if match:
        return {"count": int(match[1])}
    single = re.fullmatch(rb"count 1 ([A-Za-z]\w*(?:\.[A-Za-z]\w*)+)\n", data)
    if not single or len(single[1]) > 160:
        raise Refused(GAME_UNAVAILABLE)
    name = single[1].decode("ascii")
    if name in (YUU, "com.android", "com.google.android") or name.startswith(
        (YUU + ".", "android.", "com.android.", "com.google.android.")
    ):
        raise Refused(GAME_UNAVAILABLE)
    return {"count": 1, "only_package": name}


def _parse_games(data: bytes) -> dict[str, InstalledGame]:
    lines = data.split(b"\n")
    if (
        len(lines) > 34
        or lines[-1] != b""
        or lines[0] != f"games {len(lines) - 2}".encode()
    ):
        raise Refused(GAME_UNAVAILABLE)
    games: dict[str, InstalledGame] = {}
    uids: set[int] = set()
    for line in lines[1:-1]:
        fields = re.fullmatch(
            rb"([A-Za-z]\w*(?:\.[A-Za-z]\w*)+) (1[0-9]{4}) ([1-9][0-9]{0,15}) "
            rb"([A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)+)",
            line,
        )
        if not fields:
            raise Refused(GAME_UNAVAILABLE)
        package, uid, since, activity = fields.groups()
        name = package.decode("ascii")
        if (
            len(package) > 160
            or len(activity) > 255
            or name == YUU
            or name.startswith(("android.", "com.android.", "com.google.android."))
            or name in games
            or int(uid) in uids
        ):
            raise Refused(GAME_UNAVAILABLE)
        uids.add(int(uid))
        games[name] = InstalledGame(int(uid), int(since), activity.decode("ascii"))
    return games


_PLAY_STRIPS = (
    ("應用程式", "進行中", "幫助"),
    ("Apps", "In progress", "Help"),
    ("Apps", "In Progress", "Help"),
)
_TAB_IDS = (*PLAY_TABS, "simple-tab-2")
_TAB_ROLES = {"android.view.View", "android.widget.Button", "android.widget.TextView"}
_STATIC_TAB_CHILDREN = {
    "android.view.View",
    "android.widget.TextView",
    "android.widget.ImageView",
}
_NON_TAB_ACTIONS = (
    "long-clickable",
    "context-clickable",
    "scrollable",
    "checkable",
    "checked",
    "dismissable",
)
_TAB_STATES = ("focusable", "focused", "selected")
_INTERACTIVE_CHILD_FLAGS = ("clickable", *_NON_TAB_ACTIONS, *_TAB_STATES)


def _play_tab(owner: ET.Element) -> PlayTab:
    """Recognize an exact tab or its single noninteractive WebView label."""
    bounds = _node_bounds(owner)
    if bounds is None:
        raise Refused("play_tabs_owner_box")
    if owner.get("class") not in _TAB_ROLES:
        raise Refused("play_tabs_role")
    if (
        owner.get("clickable") != "true"
        or owner.get("enabled") != "true"
        or any(owner.get(flag, "false") != "false" for flag in _NON_TAB_ACTIONS)
        or any(
            owner.get(flag, "false") not in ("true", "false") for flag in _TAB_STATES
        )
    ):
        raise Refused("play_tabs_state")
    label = ""
    label_bounds = bounds
    for node in owner.iter("node"):
        if node is not owner and (
            node.get("class") not in _STATIC_TAB_CHILDREN
            or node.get("resource-id")
            or any(
                node.get(flag, "false") != "false" for flag in _INTERACTIVE_CHILD_FLAGS
            )
        ):
            raise Refused("play_tabs_ambiguous")
        values = {node.get(k, "").strip() for k in ("text", "content-desc")} - {""}
        if not values:
            continue
        if label or len(values) != 1:
            raise Refused("play_tabs_ambiguous")
        if node.get("enabled") != "true":
            raise Refused("play_tabs_state")
        box = _node_bounds(node)
        if box is None:
            raise Refused("play_tabs_label_box")
        if not (
            bounds[0] <= box[0] < box[2] <= bounds[2]
            and bounds[1] <= box[1] < box[3] <= bounds[3]
        ):
            raise Refused("play_tabs_bounds")
        label, label_bounds = values.pop(), box
    return PlayTab(
        owner.attrib["resource-id"],
        label,
        bounds,
        label_bounds,
        owner.get("selected") == "true",
        # Bind each complete verified button, including role, interaction
        # flags and label structure. Never retain the XML or hash the page.
        hashlib.sha256(ET.tostring(owner, encoding="utf-8")).digest(),
    )


def _check_tab_row(tabs: tuple[PlayTab, ...]) -> None:
    width, height = SEEKER_SIZE
    _, top, _, bottom = tabs[0].bounds
    overlaps: list[int] = []
    for i, tab in enumerate(tabs):
        left, y, right, end = tab.bounds
        if y < height * 3 // 4 or not (
            i * width // 3 < (left + right) // 2 < (i + 1) * width // 3
        ):
            raise Refused("play_tabs_position")
        if (y, end) != (top, bottom):
            raise Refused("play_tabs_row")
        if i:
            overlaps.append(tabs[i - 1].bounds[2] - left)
    if max(overlaps) <= 0:
        return

    # WebView can enclose fractional CSS edges before scaling to screen
    # pixels. Only a regular strip of full-width thirds can share a seam.
    # Keep every original edge in the proof. Never use these boxes for input.
    seam = 4
    if not all(0 <= overlap <= seam for overlap in overlaps) or any(
        abs(tab.bounds[0] - i * width // 3) > seam
        or abs(tab.bounds[2] - (i + 1) * width // 3) > seam
        for i, tab in enumerate(tabs)
    ):
        raise Refused("play_tabs_overlap")
    # Only the internal seams have fractional positions. Do not tolerate a
    # gap at either visible display edge. With two tabs Help is not reported.
    if tabs[0].bounds[0] != 0 or (len(tabs) == 3 and tabs[-1].bounds[2] != width):
        raise Refused("play_tabs_inset")


def _play_strip(tree: ET.Element) -> tuple[tuple[PlayTab, ...], bytes | None]:
    # This evidence is for a non-touching task switch only. Never synthesize
    # navigation targets, return WebView text or classify an arbitrary app.
    owners: dict[str, ET.Element] = {}
    heading: ET.Element | None = None
    labels = False
    for node in tree.iter("node"):
        rid = node.get("resource-id", "")
        if (
            rid == PLAY_TILE
            or node.get("editable", "false") != "false"
            or node.get("class", "").endswith(("EditText", "AutoCompleteTextView"))
        ):
            raise Refused("play_tabs_ambiguous")
        for field in ("text", "content-desc"):
            text = node.get(field, "").strip()
            if text == "Playtime" and _node_bounds(node):
                if heading is not None and heading is not node:
                    raise Refused("play_tabs_ambiguous")
                heading = node
            if any(text in row[:2] for row in _PLAY_STRIPS):
                labels = True
        key = rid.removeprefix(YUU + ":id/")
        if key in _TAB_IDS:
            if key in owners:
                raise Refused("play_tabs_ambiguous")
            owners[key] = node
    if not owners:
        if labels:
            raise Refused("play_labels_only")
        raise Refused("play_title_only" if heading is not None else "play_no_tabs")
    if not all(key in owners for key in PLAY_TABS):
        raise Refused("play_tabs_partial")
    tabs = tuple(_play_tab(owners[key]) for key in _TAB_IDS if key in owners)
    if not any(
        tuple(t.label for t in tabs) == row[: len(tabs)] for row in _PLAY_STRIPS
    ):
        raise Refused("play_tabs_labels")
    if sum(t.selected for t in tabs) > 1:
        raise Refused("play_tabs_state")
    # Without the WebView title, require all three independently identified
    # controls, including Help. Two bare labels cannot establish a public page.
    title = None
    if heading is not None:
        if heading.get("class") not in _STATIC_TAB_CHILDREN | {
            "android.webkit.WebView"
        }:
            raise Refused("play_tabs_role")
        # A WebView can also own the entire page. Bind all attributes of
        # the heading itself, including interaction state, without its children.
        marker = ET.Element(heading.tag, heading.attrib)
        title = hashlib.sha256(ET.tostring(marker, encoding="utf-8")).digest()
    elif len(tabs) != 3:
        raise Refused("play_title_missing")
    _check_tab_row(tabs)
    return tabs, title


def _play_surface(*, expected_page: tuple[int, str] | None = None) -> GameSurface:
    layers: list[PlayLayer] = []
    surface, _, tree = _checked_navigation(layers=layers, expected_page=expected_page)
    if surface[0] != PLAY_COMPONENT or not layers:
        raise Refused(GAME_UNAVAILABLE)
    task = _play_task_id(layers[0], selection=True)
    tabs, title = _play_strip(tree)
    return GameSurface(
        surface,
        task,
        len(layers) == 2 and layers[1].component == HOME_COMPONENT.encode(),
        tabs,
        title,
    )


def play_games(
    args: list[Any], *, start: bool, choice: GameChoice | None
) -> dict[str, Any]:
    """Bind one explicit Play game launch to an unlocked, verified yuu Playtime view."""
    if not PHYSICAL or (not start and args):
        raise Refused(GAME_UNAVAILABLE)
    if start and (
        choice is None
        or len(args) != 2
        or not isinstance(args[0], str)
        or args[0] not in choice.games
        or args[1] != choice.ref
        or time.monotonic() >= choice.until
        or STATE.stat().st_mtime_ns != choice.epoch
    ):
        raise Refused(GAME_UNAVAILABLE)
    global _choice
    budget = _display_deadline.set(time.monotonic() + 40)
    try:
        verify_seeker()
        surface = _play_surface()
        if start and (choice is None or surface != choice.surface):
            raise Refused(GAME_UNAVAILABLE)
        raw = _game_request(surface=surface)
        games = _parse_games(raw)
        if not start and _play_surface() != surface:
            raise Refused(GAME_UNAVAILABLE)
        epoch = STATE.stat().st_mtime_ns
        if not start:
            if not games:
                return {"packages": []}
            ref = secrets.token_hex(12)
            _choice = GameChoice(ref, time.monotonic() + 60, epoch, surface, games)
            return {"packages": sorted(games), "selection": ref}
        if (
            choice is None
            or games != choice.games
            or epoch != choice.epoch
            or time.monotonic() >= choice.until
        ):
            raise Refused(GAME_UNAVAILABLE)
        # Send only an index into the handset's list. The helper rechecks
        # that exact list and foreground task immediately before dispatch.
        launch = GameLaunch(
            list(games).index(args[0]),
            choice.until,
            epoch,
            hashlib.sha256(raw).digest(),
        )
        if _game_request(surface=surface, launch=launch) != b"S":
            raise Refused(GAME_UNAVAILABLE)
        return {"ok": True}
    except subprocess.TimeoutExpired:
        # A read timeout never issues a choice. Do not infer the result of a
        # start from a timeout, even if the last known page was still public.
        if start:
            raise Refused(GAME_UNAVAILABLE) from None
        raise Refused("Playtime verification timed out.") from None
    finally:
        _display_deadline.reset(budget)


def display_payload() -> bytes:
    try:
        payload = DISPLAY_DEX.read_bytes()
    except OSError:
        raise Refused("Display activity unavailable.") from None
    if hashlib.sha256(payload).hexdigest() != DISPLAY_DIGEST:
        raise Refused("Display activity unavailable.")
    return payload


def cover_focus() -> bytes:
    # Metadata only, after the device has confirmed trust. Require the exact
    # foreground system shade, never a keyboard, challenge or occluding app.
    if keyguard_showing(require_cover=True) is not True:
        raise Refused(OFF_SCREEN)
    displays = adb("shell", "dumpsys", "window", "displays", timeout=3)
    focus = re.findall(rb"(?m)^[ \t]*mCurrentFocus=([^\r\n]+)", displays)
    if (
        len(focus) != 1
        or not re.fullmatch(
            rb"Window\{[a-fA-F0-9]+ u0 NotificationShade\}", focus[0].strip()
        )
        or re.findall(rb"\bcur=([0-9]+x[0-9]+)\b", displays) != [b"1200x2670"]
    ):
        raise Refused(OFF_SCREEN)
    return focus[0].strip()


def verified_cover() -> bool:
    try:
        focus = cover_focus()
        verified: dict[str, tuple[bytes, bytes]] = {}
        while candidate := visible_surface(focus, (), verified, cover=True):
            verify_edge_owner(candidate, verified)
            if cover_focus() != focus:
                return False
        # A non-focusable overlay may leave the focus token unchanged.
        return (
            cover_focus() == focus
            and visible_surface(focus, (), verified, cover=True) is None
        )
    except Refused:
        # Never disclose a window diagnostic from behind the cover.
        return False


def trusted_resume() -> dict[str, bool | str]:
    """Bind the owner-requested wake, optional dismissal and verified page."""
    error = "Cannot verify trusted display."
    if (
        not PHYSICAL
        or adb("shell", "getprop", "ro.build.version.release", timeout=2).strip()
        != b"16"
        or adb("shell", "getprop", "sys.boot_completed", timeout=2).strip() != b"1"
    ):
        raise Refused(error)
    reply: dict[str, bool | str] = {
        "woke": False,
        "state": "check_display",
        "cover_dismissed": False,
    }
    asleep = display_asleep()
    if asleep is None:
        return reply
    payload = display_payload()
    command = (
        DISPLAY_COMMAND.replace("@size@", str(len(payload))).rstrip()
        + " --trusted-resume"
    )
    try:
        with subprocess.Popen(
            [*adb_prefix(), "shell", "-T", command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        ) as proc:
            try:
                source, sink = proc.stdout, proc.stdin
                if (
                    source is None
                    or sink is None
                    or sink.write(payload) != len(payload)
                ):
                    raise Refused(error)

                def marker() -> bytes:
                    if (
                        source is None
                        or not select.select([source], [], [], display_timeout(6))[0]
                    ):
                        raise Refused(error)
                    return source.read(1)

                status = marker()
                if status in (b"L", b"U"):
                    extra, _ = proc.communicate(timeout=display_timeout(3))
                    if extra or proc.returncode:
                        raise Refused(error)
                    if status == b"L":
                        reply["state"] = "local_unlock_required"
                    return reply
                if status not in (b"A", b"S"):
                    raise Refused(error)
                if (status == b"S") != asleep or display_asleep() is not asleep:
                    return reply
                if asleep:
                    gesture("wake", [])
                    reply["woke"] = True
                    time.sleep(0.5)
                    if display_asleep() is not False:
                        return reply
                if sink.write(b"\x01") != 1:
                    raise Refused(error)
                marker_after_wake = marker()
                if marker_after_wake == b"U":
                    return reply
                covered = marker_after_wake == b"C"
                if covered:
                    if not verified_cover():
                        return reply
                    # Only this byte permits an Android system request. No
                    # credentials, swipes or requests to unknown windows.
                    if sink.write(b"\x02") != 1 or marker() != b"D":
                        raise Refused(error)
                elif marker_after_wake != b"O":
                    raise Refused(error)
                proof, _ = proc.communicate(timeout=display_timeout(5))
                if proc.returncode or len(proof) != 8:
                    raise Refused(error)
            finally:
                if proc.poll() is None:
                    if proc.stdin is not None:
                        proc.stdin.close()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
    except (OSError, subprocess.TimeoutExpired):
        raise Refused(error) from None
    task, play = divmod(int.from_bytes(proof, "big"), 2)
    if (
        not 0 < task < 2**31
        or display_asleep() is not False
        or keyguard_showing() is not False
    ):
        raise Refused(error)
    # No task identifiers leave the controller. Check both sides of the
    # hierarchy read under this same private-session lock.
    layers: list[PlayLayer] = []
    expected = (task, PLAY_COMPONENT if play else HOME_COMPONENT)
    try:
        if play:
            _play_surface(expected_page=expected)
        else:
            page, items = phone_navigation(layers=layers, expected_page=expected)
            if (
                not layers
                or (_play_task_id(layers[0]), page[0]) != expected
                or on_play_tab(items)
            ):
                raise Refused(error)
    except Refused:
        # A failed resume must not identify an obstruction or private field.
        raise Refused(error) from None
    return {"woke": asleep, "state": "verified_yuu", "cover_dismissed": covered}


def resume_yuu() -> dict[str, bool | str]:
    """Wake only from verified sleep. Do not query tasks or dismiss any cover."""
    asleep = display_asleep()
    if asleep is None:
        return {"woke": False, "state": "check_display"}
    if asleep:
        gesture("wake", [])
        # Let Android settle after wake. Never retry a key or navigate here.
        time.sleep(0.5)
        if display_asleep() is not False:
            return {"woke": True, "state": "check_display"}
    guard = keyguard_showing()
    if guard is None:
        return {"woke": asleep, "state": "check_display"}
    return {"woke": asleep, "state": "local_unlock_required" if guard else "awake"}


def display_request() -> dict[str, bool]:
    """One native signal. No wake lock, timer, key, tap or setting change."""
    budget = _display_deadline.set(time.monotonic() + 18)
    try:
        verify_seeker()
        return display_signal()
    finally:
        _display_deadline.reset(budget)


def display_signal() -> dict[str, bool]:
    if (
        not PHYSICAL
        or adb("shell", "getprop", "ro.build.version.release", timeout=2).strip()
        != b"16"
        or display_asleep() is not False
    ):
        raise Refused("Display activity unavailable.")
    payload = display_payload()
    expected, items = phone_navigation()
    tab = on_play_tab(items)
    display_timeout(5)
    # dd consumes exactly the pinned bytes. ART reads the one-byte release
    # only after the controller checks the window and public UI a second time.
    command = DISPLAY_COMMAND.replace("@size@", str(len(payload)))
    try:
        with subprocess.Popen(
            [*adb_prefix(), "shell", "-T", command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        ) as proc:
            try:
                if (
                    proc.stdin is None
                    or proc.stdout is None
                    or proc.stdin.write(payload) != len(payload)
                    or not select.select([proc.stdout], [], [], display_timeout(5))[0]
                    or proc.stdout.read(1) != b"R"
                    or display_asleep() is not False
                ):
                    raise Refused("Display activity unavailable.")
                current, fresh = phone_navigation()
                if current != expected or on_play_tab(fresh) != tab:
                    raise Refused("Display activity expired.")
                output, _ = proc.communicate(input=b"\x01", timeout=display_timeout(5))
                if proc.returncode or output != b"activity\n":
                    raise Refused("Display activity unconfirmed.")
            finally:
                if proc.poll() is None:
                    # Send EOF without a release. Let the remote shell remove
                    # its temporary directory before disconnecting the client.
                    if proc.stdin is not None:
                        proc.stdin.close()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
    except (OSError, subprocess.TimeoutExpired):
        raise Refused("Display activity unconfirmed.") from None
    return {"ok": True}


def physical_request(request: list[Any]) -> Any:
    action, *args = request
    if request == ["yuu"]:
        return launch("yuu")
    if request == ["wake"] and display_asleep() is True:
        return gesture("wake", [])
    if request == ["ui"]:
        return phone_navigation()[1]
    if request == ["resume-yuu"]:
        return resume_yuu()
    if request == ["resume-trusted-yuu"]:
        budget = _display_deadline.set(time.monotonic() + 30)
        try:
            return trusted_resume()
        finally:
            _display_deadline.reset(budget)
    if action == "tap":
        expected, items = phone_navigation()
        verify_play_target(items, args)
    elif action == "swipe":
        # A zero-length swipe is a tap. Accept only the four central
        # navigation gestures produced by the CLI, away from system edges.
        if args not in (
            [600, 2065, 600, 730, 500],
            [600, 730, 600, 2065, 500],
            [983, 1335, 217, 1335, 500],
            [217, 1335, 983, 1335, 500],
        ):
            raise Refused("Use a supported yuu navigation swipe.")
        expected, items = phone_navigation()
        on_play_tab(items)
    elif request in (["back"], ["home"]):
        expected, items = phone_navigation()
        on_play_tab(items)
    else:
        raise Refused("Use the Seeker directly for private or Google Play actions.")
    if b"\0" in expected[1] and action != "tap":
        raise Refused("Use a verified Playtime tab.")
    return gesture(action, args, expected=expected, agent=True)


def check_deadline(until: float | None) -> None:
    if until is not None and time.monotonic() >= until:
        raise Refused("Operator authorization expired.")


def launch(action: str, *, until: float | None = None) -> dict[str, str]:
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
        # A launcher activity need not have CATEGORY_DEFAULT. Resolve the
        # exact package's launcher as Android does, then launch it explicitly.
        launcher = [
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
        ]
        result = adb(
            "shell",
            "cmd",
            "package",
            "resolve-activity",
            "--brief",
            *launcher,
            "-p",
            YUU,
        )
        component = result.strip().split(b"\n")[-1]
        if (
            len(component) > 512
            or not component.startswith(YUU.encode() + b"/")
            or not re.fullmatch(
                rb"\.?[A-Za-z_][A-Za-z0-9_.]*", component.split(b"/", 1)[1]
            )
        ):
            raise Refused("Cannot find the installed yuu HK & Macau launcher.")
        intent = [*launcher, "-n", component.decode("ascii")]
    if PHYSICAL:
        require_phone_launch()
        check_deadline(until)
    result = adb("shell", "am", "start", "-W", *intent)
    if b"Status: ok" not in result:
        raise Refused("Android did not confirm the launch.")
    try:
        focused = foreground().partition("/")[0]
    except (Refused, subprocess.TimeoutExpired):
        if action != "yuu":
            raise
        # Acknowledged, but the window may still be transitioning. Never
        # infer success or relaunch the activity from an uncertain result.
        focused = "unknown"
    if PHYSICAL and focused not in (YUU, STORE):
        focused = "unknown"
    return {"requested": action, "foreground": focused}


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


def drain_setup_gesture() -> None:
    # Called under the session lock. A disconnected setup client can leave a
    # gesture in flight. The worker rechecks its deadline under this lock.
    if SETUP.is_socket():
        with SETUP.with_suffix(".lock").open("rb") as gesture:
            fcntl.flock(gesture, fcntl.LOCK_EX)


def release_pending() -> bool:
    # Caller holds the device lock. Only the exact committed byte authorizes
    # cleanup. Missing data, a legacy empty marker or a torn grant stay private.
    gate = STATE / "releasing"
    try:
        with gate.open("rb") as stream:
            committed = stream.read(2) == b"\x01"
    except FileNotFoundError:
        return False
    if not committed:
        return True
    gate.unlink()
    return False


def dispatch(request: Any) -> Any:
    global _choice
    choice, _choice = _choice, None
    if not isinstance(request, list) or not request or not isinstance(request[0], str):
        raise Refused("Invalid command.")
    action, *args = request
    if PHYSICAL:
        import seeker_play

        # A previous frame cannot survive an operator session, launches, or
        # unrelated navigation. Only this process holds the frame reference.
        if action not in (
            "game-status",
            "game-tap",
            "game-swipe",
            "game-back",
            "game-return-yuu",
            "game-activity",
            "status",
            "health",
        ):
            seeker_play.forget()
    if request == ["operator-check"]:
        return operator_check()
    if request in (["operator"], ["pause"]):
        if request == ["operator"] and SETUP.is_socket():
            raise Refused("Finish initial setup before login.")
        drain_setup_gesture()
        (STATE / "private").touch(mode=0o600)
        (STATE / "releasing").unlink(missing_ok=True)
        # A new pause or operator request cancels any in-flight offer to
        # resume. Only the authenticated viewer can create a fresh offer.
        (WEB / "confirming").unlink(missing_ok=True)
        if request == ["pause"]:
            (WEB / "pending").unlink(missing_ok=True)
            return {"private": True}
        if (STATE / "login").exists():
            raise Refused("Close the desktop operator session first. Agent paused.")
        # A session can expire between this command and the browser visit.
        # Record the request even if the viewer has yet to clear its old lock.
        (WEB / "pending").touch(mode=0o600)
        return {"private": True, "operator_requested": True}
    if (
        any(
            p.exists()
            for p in (
                STATE / "private",
                STATE / "login",
                WEB / "active",
            )
        )
        or release_pending()
    ):
        if PHYSICAL:
            seeker_play.forget()
        if request == ["status"]:
            return {"private": True}
        raise Refused("Private mode. Only the operator can resume control.")
    if action in ("play-games", "play-start"):
        return play_games(args, start=action == "play-start", choice=choice)
    if action in ("play-count", "recent-game"):
        if not PHYSICAL or args:
            raise Refused("Game check unavailable.")
        verify_seeker()
        return game_count() if action == "play-count" else recent_game()
    if action.startswith("game-"):
        if not PHYSICAL:
            raise Refused("Game control requires the dedicated Seeker.")
        return seeker_play.dispatch(request)
    if not PHYSICAL and SETUP.is_socket():
        return initial_setup(request)
    if PHYSICAL and request == ["keep-awake"]:
        return display_request()
    if PHYSICAL:
        verify_seeker()
    if request == ["health"]:
        return phone_health()
    if request == ["yuu-status"]:
        return yuu_status()
    if request == ["yuu-apk"]:
        return install_yuu_apk()
    if request == ["status"]:
        release = adb("shell", "getprop", "ro.build.version.release").strip()
        if not re.fullmatch(rb"[0-9]{1,2}(?:\.[0-9]{1,2})?", release):
            raise Refused("Cannot verify Android version.")
        return {
            **({"viewport": list(SEEKER_SIZE)} if PHYSICAL else {}),
            "private": False,
            "setup_required": False,
            "node": os.environ.get("NODE_NAME"),
            "android_version": release.decode("ascii"),
            "booted": adb("shell", "getprop", "sys.boot_completed").strip() == b"1",
            "play_store": installed(STORE),
            "yuu": installed(YUU),
        }
    if PHYSICAL:
        return physical_request(request)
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

    try:
        window = foreground()
    except NoFocusedWindow:
        # A sleeping display may have no focused activity. Wake once without
        # dismissing keyguard, reading the screen or replaying any other input.
        if request == ["wake"] and display_asleep() is True:
            return gesture("wake", [])
        raise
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
    if action == "text" and len(args) == 1 and isinstance(args[0], str):
        # adb shell interprets a remote command. Reject all shell metacharacters.
        if not re.fullmatch(r"[a-zA-Z0-9 ._@+-]{1,120}", args[0]):
            raise Refused("Only simple non-sensitive text is supported.")
        adb("shell", "input", "text", args[0].replace(" ", "%s"))
        return {"ok": True}
    return gesture(action, args)


def gesture(
    action: str,
    args: list[Any],
    *,
    expected: Surface | None = None,
    until: float | None = None,
    agent: bool = False,
) -> dict[str, bool]:
    """The operator page sends only bounded touches and fixed navigation keys."""
    purpose: Literal["recheck", "gesture"] = "recheck" if agent else "gesture"
    if action in KEYS and not args:
        # Agent navigation filters sign-in activities before supplying a
        # surface. The owner can also go Back from their painted yuu login.
        if (
            PHYSICAL
            and expected is not None
            and (
                expected[0].partition("/")[0] != YUU
                or unlocked_window(purpose=purpose) != expected
            )
        ):
            raise Refused(OFF_SCREEN)
        code = {"wake": "WAKEUP", "delete": "DEL"}.get(action, action.upper())
        check_deadline(until)
        adb("shell", "input", "keyevent", "KEYCODE_" + code)
    elif action in {"tap", "swipe"}:
        width, height = SEEKER_SIZE if PHYSICAL else (720, 1280)
        limits = (
            [width, height] if action == "tap" else [width, height, width, height, 3001]
        )
        if len(args) != len(limits) or any(
            type(n) is not int or n < 0 or n >= limit for n, limit in zip(args, limits)
        ):
            raise Refused("Coordinates or duration out of range.")
        if PHYSICAL:
            current = unlocked_window(tuple(args), purpose=purpose)
            if current[0].partition("/")[0] != YUU or (
                expected is not None and current != expected
            ):
                raise Refused(OFF_SCREEN)
        check_deadline(until)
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
                    with locked():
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
    if PHYSICAL and action != "pause":
        sys.exit("Use the authenticated viewer to resume Seeker control.")
    # Acknowledge only after any in-flight response has drained. Kept on the PVC.
    with locked():
        drain_setup_gesture()
        marker = STATE / "private"
        login = STATE / "login"
        if action in {"resume", "begin-login"} and (WEB / "active").exists():
            sys.exit("Browser operator session active. Close it before resuming.")
        if action in {"resume", "begin-login", "pause"}:
            (WEB / "pending").unlink(missing_ok=True)
            (WEB / "confirming").unlink(missing_ok=True)
        if action == "resume":
            if login.exists():
                sys.exit("Operator login still active. Close scrcpy before resuming.")
            marker.unlink(missing_ok=True)
            (STATE / "releasing").unlink(missing_ok=True)
        elif action in {"pause", "begin-login", "end-login"}:
            marker.touch(mode=0o600)
            (STATE / "releasing").unlink(missing_ok=True)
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
    # The game helper imports this module for the same device lock, time
    # budget and verified USB transport. Do not initialize a second copy.
    sys.modules["control"] = sys.modules[__name__]
    if len(sys.argv) == 2:
        private_mode(sys.argv[1])
    elif len(sys.argv) == 1:
        context()
        yuu_apk.clean_staging()
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("0.0.0.0", 8443), Handler) as server:
            server.serve_forever()
    else:
        sys.exit("Use the operator session script.")
