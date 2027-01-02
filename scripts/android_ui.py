"""Short-lived, package-scoped operations over the existing authenticated bridge."""

import base64
import binascii
import errno
import os
import re
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import android_mcp as bridge

YUU = "com.yuurewards.app"
PACKAGE = re.compile(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+", re.ASCII)
SERVICE_ID = YUU + ":id/serviceNameTextView"
# Default portrait viewport for servers that do not report a native screen.
WIDTH, HEIGHT = 720, 1280
VIEWPORTS = frozenset(((WIDTH, HEIGHT), (1200, 2670)))
BOUNDS = re.compile(r"\[(\d{1,4}),(\d{1,4})\]\[(\d{1,4}),(\d{1,4})\]", re.ASCII)
GAME_STATES = frozenset(
    (
        "asleep",
        "locked",
        "not_game",
        "obstructed",
        "sensitive",
        "unavailable",
        "unsupported",
    )
)
GAME_SIZES = frozenset(((600, 1335), (1335, 600)))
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
GAME_CHECKS = frozenset(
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
        "layer_above_app",
        "layer_above_app_no_touch",
        "layer_above_child",
        "layer_above_child_no_touch",
        "layer_above_overlay",
        "layer_above_overlay_no_touch",
        "layer_above_input",
        "layer_above_notice",
        "layer_above_system",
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
GAME_PREFLIGHT_CHECKS = frozenset(
    {
        "controls_embedded",
        "controls_policy",
        "controls_limit",
        "task_isolation",
        "changing",
        "unavailable",
        "obstructed",
    }
)
GAME_STABILITY_CHECKS = frozenset(
    {
        "identity_changed",
        "input_changed",
        "observer_busy",
        "observer_initial",
        "observer_changed",
        "controls_changed",
        "window_changed",
    }
)
GAME_FRAME = re.compile(r"[0-9a-f]{24}", re.ASCII)
MAX_PNG_BYTES = 3_500_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB`\x82"
PRIVATE = re.compile(
    r"password|passcode|sign[ _-]?in|log[ _-]?in|verification code|one.time|"
    r"(?:^|[^a-z])(?:otp|pin)(?:$|[^a-z])|credential|密碼|驗證碼|验证码|登入|登录|一次性密",
    re.IGNORECASE,
)
# Snapshot text is opt-in by vocabulary. Never dump a hierarchy, even on errors.
LABELS = {
    "主頁",
    "任務",
    "探索",
    "最新優惠",
    "yuu 玩樂",
    "Playtime",
    "應用程式",
    "進行中",
    "幫助",
    "打開目錄",
    "關閉",
    "返回",
    "取消",
    "更多",
    "設定",
    "全部",
    "為你推薦",
    "Settings",
    "Help",
    "Home",
    "Back",
    "Close",
    "Cancel",
    "Apps",
    "Active",
    "Next",
    "Search",
    "yuu",
    "常見問題 & 支援",
}


class Failure(Exception):
    """Only fixed, non-personal reason codes cross the CLI boundary."""


class CheckRefused(Failure):
    error = ""

    def __init__(self, check: str):
        super().__init__(self.error)
        self.check = check


class CaptureRefused(CheckRefused):
    error = "game_frame_unavailable"


class PreflightRefused(CheckRefused):
    error = "game_preflight_blocked"


@dataclass(frozen=True)
class Node:
    text: str
    desc: str
    rid: str
    bounds: tuple[int, int, int, int]
    enabled: bool
    clickable: bool

    def matches(self, text: str | None, rid: str | None) -> bool:
        return (text is None or text in (self.text, self.desc)) and (
            rid is None or self.rid == rid
        )

    def summary(self, app: str) -> dict[str, Any]:
        data: dict[str, Any] = {
            "bounds": self.bounds,
            "enabled": self.enabled,
            "clickable": self.clickable,
        }
        label = next((s for s in (self.text, self.desc) if s in LABELS), None)
        if label:
            data["text"] = label
        if re.fullmatch(
            re.escape(app) + r":id/[a-zA-Z_]{1,48}|simple-tab-[012]", self.rid
        ):
            data["id"] = self.rid
        return data


@dataclass
class Screen:
    nodes: list[Node]
    truncated: bool
    viewport: tuple[int, int] = (WIDTH, HEIGHT)

    def has(self, text: str | None, rid: str | None = None) -> bool:
        return any(n.matches(text, rid) for n in self.nodes)

    def target(self, text: str | None, rid: str | None) -> Node:
        if self.truncated:
            raise Failure("truncated_ui")
        matches = [n for n in self.nodes if n.matches(text, rid)]
        if not matches:
            raise Failure("not_found")
        if len(matches) > 1:
            raise Failure("ambiguous")
        node = matches[0]
        if not node.enabled:
            raise Failure("disabled")
        # yuu exposes the service tile's TextView, not its clickable container.
        tile = node.matches("yuu 玩樂", SERVICE_ID) and self.has("主頁")
        if node.bounds == (0, 0, *self.viewport) or not (node.clickable or tile):
            raise Failure("not_actionable")
        return node


def parse_viewport(value: Any) -> tuple[int, int]:
    if (
        not isinstance(value, list)
        or len(value) != 2
        or type(value[0]) is not int
        or type(value[1]) is not int
        or (value[0], value[1]) not in VIEWPORTS
    ):
        raise Failure("invalid_reply")
    return value[0], value[1]


def parse_screen(
    raw: Any, app: str, viewport: tuple[int, int] = (WIDTH, HEIGHT)
) -> Screen:
    if viewport not in VIEWPORTS:
        raise Failure("unsupported_viewport")
    width, height = viewport
    if not isinstance(raw, list) or len(raw) > 150:
        raise Failure("invalid_ui")
    visible = []
    for row in raw:
        if not isinstance(row, dict) or row.get("package") != app:
            raise Failure("wrong_app")
        fields: list[str] = []
        for name in ("text", "content-desc", "resource-id", "bounds"):
            field = row.get(name)
            if not isinstance(field, str) or len(field) > 160:
                raise Failure("invalid_ui")
            fields.append(field)
        text, desc, rid, bounds = fields
        if PRIVATE.search(f"{text} {desc} {rid}"):
            raise Failure("private_screen")
        match = BOUNDS.fullmatch(bounds)
        if not match:
            raise Failure("invalid_bounds")
        left, top, right, bottom = map(int, match.groups())
        if not (left < right and top < bottom):
            continue  # Android also includes clipped and off-screen nodes.
        if right > width or bottom > height:
            raise Failure("unsupported_viewport")
        visible.append(
            Node(
                text,
                desc,
                rid,
                (left, top, right, bottom),
                row.get("enabled") == "true",
                row.get("clickable") == "true",
            )
        )
    return Screen(visible, len(raw) == 150, viewport)


PLAY_TAB_CHECKS = frozenset(
    {
        "play_no_tabs",
        "play_title_only",
        "play_labels_only",
        "play_tabs_partial",
        "play_title_missing",
        "play_tabs_ambiguous",
        "play_tabs_role",
        "play_tabs_state",
        "play_tabs_labels",
        "play_tabs_bounds",
        "play_tabs_owner_box",
        "play_tabs_label_box",
        "play_tabs_position",
        "play_tabs_row",
        "play_tabs_overlap",
        "play_tabs_inset",
    }
)


def read(action: str, *args: str | int) -> Any:
    try:
        value = bridge.command(action, *args)
    except bridge.ToolError as err:
        message = str(err)
        if message.startswith("Private mode."):
            raise Failure("private") from None
        if message == "Game check unavailable.":
            raise Failure("game_check_unavailable") from None
        if action == "play-games":
            if message in PLAY_TAB_CHECKS:
                raise Failure(message) from None
            if message == "Cannot verify Playtime task.":
                raise Failure("play_task_unverified") from None
            if message in (
                "Display activity expired.",
                "Playtime verification timed out.",
            ):
                raise Failure("play_check_timeout") from None
            if message == "Invalid request or timed out device operation.":
                raise Failure("controller_rejected") from None
        if (
            action in ("ui", "play-games")
            and message == "Cannot verify the yuu Play tab."
        ):
            raise Failure("play_tab_unverified") from None
        if (
            action in ("ui", "play-games")
            and message == "Too many visible items to verify."
        ):
            raise Failure("navigation_limit") from None
        if message == "Device operation failed. Check boot and ADB readiness.":
            raise Failure("device_unavailable") from None
        if action == "game-screen" and message.startswith("Game capture failed. "):
            check = message.removeprefix("Game capture failed. ")
            if check in CAPTURE_CHECKS:
                raise CaptureRefused(check) from None
        if (
            message
            == "Game operation unavailable. Check the game and request a new frame."
        ):
            raise Failure("game_frame_unavailable") from None
        if message.startswith(("Sign-in window.", "Password field visible.")):
            raise Failure("private_screen") from None
        if message == "Unlock the Seeker locally and keep it in portrait orientation.":
            raise Failure("check_unlock_and_portrait") from None
        if message == "Use the dedicated Seeker with yuu or the home screen visible.":
            raise Failure("check_foreground") from None
        if message in {
            "window_list",
            "window_header",
            "window_owner",
            "window_frame",
            "window_display",
            "window_visibility",
            "window_surface",
            "window_identity",
            "window_bounds",
            "window_decoration",
            "window_decoration_input",
            "window_decoration_trust",
            "window_decoration_shape",
            "window_shade",
            "window_panel",
            "window_system_bar",
            "window_system_overlay",
            "window_other_overlay",
            "window_play_covered",
            "window_play_background",
            "window_mixed_ui",
            "window_taskbar_bounds",
            "window_taskbar_flags",
            "window_taskbar_region",
        }:
            raise Failure(message) from None
        if message == "Unverified Seeker model or display size.":
            raise Failure("unsupported_device") from None
        if message in (
            "Cannot verify the foreground window.",
            "Could not read the UI hierarchy.",
        ):
            raise Failure("transition") from None
        if message.startswith("yuu is not responding."):
            raise Failure("not_responding") from None
        raise Failure("bridge_unavailable") from None
    except (KeyError, TypeError, ValueError):
        raise Failure("invalid_reply") from None
    return value


def validate_frame(value: Any, error: str = "invalid_reply") -> str:
    if not isinstance(value, str) or not GAME_FRAME.fullmatch(value):
        raise Failure(error)
    return value


def validate_game_package(value: Any, error: str = "invalid_reply") -> str:
    if (
        not isinstance(value, str)
        or len(value) > 160
        or not PACKAGE.fullmatch(value)
        or value == YUU
        or value.startswith(("android.", "com.android.", "com.google.android."))
    ):
        raise Failure(error)
    return value


def parse_game_status(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise Failure("invalid_reply")
    state = raw.get("state")
    if not isinstance(state, str):
        raise Failure("invalid_reply")
    if state in GAME_STATES:
        if set(raw) != {"state"}:
            raise Failure("invalid_reply")
        return {"state": state}
    if state != "ready" or set(raw) != {"state", "package", "width", "height"}:
        raise Failure("invalid_reply")
    package = validate_game_package(raw["package"])
    width, height = raw["width"], raw["height"]
    if (
        type(width) is not int
        or type(height) is not int
        or (width, height) not in GAME_SIZES
    ):
        raise Failure("invalid_reply")
    return {
        "state": "ready",
        "package": package,
        "width": width,
        "height": height,
    }


def parse_game_preflight(raw: Any, *, explain: bool = False) -> str:
    if not isinstance(raw, dict) or set(raw) != {"check"}:
        raise Failure("invalid_reply")
    check = raw["check"]
    if not isinstance(check, str):
        raise Failure("invalid_reply")
    if (
        check != "controls_clear"
        and check not in GAME_PREFLIGHT_CHECKS
        and not (explain and check in GAME_STABILITY_CHECKS)
    ):
        raise Failure("invalid_reply")
    return check


def valid_png(data: bytes, width: int, height: int) -> bool:
    if len(data) < 45 or data[:8] != PNG_SIGNATURE:
        return False
    if data[8:12] != b"\x00\x00\x00\r" or data[12:16] != b"IHDR":
        return False
    png_width = int.from_bytes(data[16:20], "big")
    png_height = int.from_bytes(data[20:24], "big")
    if (png_width, png_height) != (width, height):
        return False
    return data[-12:] == PNG_IEND


def parse_game_screen(
    raw: Any, package: str, width: int, height: int
) -> tuple[dict[str, Any], bytes]:
    if not isinstance(raw, dict) or set(raw) != {
        "package",
        "width",
        "height",
        "frame",
        "png",
    }:
        raise Failure("invalid_reply")
    if (
        not isinstance(raw["package"], str)
        or raw["package"] != package
        or type(raw["width"]) is not int
        or raw["width"] != width
        or type(raw["height"]) is not int
        or raw["height"] != height
    ):
        raise Failure("invalid_reply")
    frame = validate_frame(raw["frame"])
    encoded = raw["png"]
    if not isinstance(encoded, str) or not encoded:
        raise Failure("invalid_reply")
    if len(encoded) > 4 * ((MAX_PNG_BYTES + 2) // 3):
        raise Failure("invalid_reply")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise Failure("invalid_reply") from None
    if len(data) > MAX_PNG_BYTES or not valid_png(data, width, height):
        raise Failure("invalid_reply")
    return (
        {
            "package": package,
            "frame": frame,
            "width": width,
            "height": height,
        },
        data,
    )


def normalize_output(raw: str) -> tuple[Path, str]:
    if (
        not raw
        or "\x00" in raw
        or raw.endswith("/")
        or (os.altsep and raw.endswith(os.altsep))
    ):
        raise Failure("invalid_output")
    if os.path.basename(raw) in ("", ".", ".."):
        raise Failure("invalid_output")
    path = Path(os.path.abspath(raw))
    if path.name in ("", ".", "..") or path == Path(path.anchor):
        raise Failure("invalid_output")
    return path, path.name


def check_output_new(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:-1]:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError:
            raise Failure("invalid_output") from None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise Failure("invalid_output")
    try:
        os.lstat(path)
    except FileNotFoundError:
        return
    except OSError:
        raise Failure("invalid_output") from None
    raise Failure("output_exists")


def _output_failure(err: OSError) -> Failure:
    if err.errno == errno.EEXIST:
        return Failure("output_exists")
    return Failure("invalid_output")


def _open_new_file(path: Path) -> tuple[int, int]:
    try:
        dir_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        raise Failure("invalid_output") from None
    try:
        for part in path.parts[1:-1]:
            try:
                child = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=dir_fd,
                )
            except OSError as err:
                raise _output_failure(err) from None
            os.close(dir_fd)
            dir_fd = child
        try:
            file_fd = os.open(
                path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dir_fd,
            )
        except OSError as err:
            raise _output_failure(err) from None
        return dir_fd, file_fd
    except BaseException:
        os.close(dir_fd)
        raise


def write_new_file(
    path: Path, data: bytes, *, deliver: Callable[[], None] | None = None
) -> None:
    dir_fd, file_fd = _open_new_file(path)
    try:
        view = memoryview(data)
        while view:
            try:
                written = os.write(file_fd, view)
            except OSError:
                raise Failure("invalid_output") from None
            if written <= 0:
                raise Failure("invalid_output")
            view = view[written:]
        # Keep both descriptors until the consumer has the generated path.
        # A broken pipe is a failed delivery, even after a complete write.
        if deliver is not None:
            deliver()
    except BaseException:
        try:
            entry = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            if os.path.samestat(entry, os.fstat(file_fd)):
                os.unlink(path.name, dir_fd=dir_fd)
        except OSError:
            raise Failure("check_partial_output") from None
        raise
    finally:
        os.close(file_fd)
        os.close(dir_fd)


def diagnostics(action: str) -> dict[str, Any]:
    """Keep unknown server fields and error strings out of agent output."""
    data = read(action)
    if not isinstance(data, dict):
        raise Failure("invalid_reply")
    extra: dict[str, Any] = {}
    flags: tuple[str, ...]
    if action == "status":
        if data.get("private") is True:
            return {"private": True}
        flags = ("private", "setup_required", "booted", "play_store", "yuu")
        if data.get("private") is not False:
            raise Failure("invalid_reply")
        if "viewport" in data:
            extra["viewport"] = list(parse_viewport(data["viewport"]))
        if "android_version" in data:
            version = data["android_version"]
            if not isinstance(version, str) or not re.fullmatch(
                r"[0-9]{1,2}(?:\.[0-9]{1,2})?", version
            ):
                raise Failure("invalid_reply")
            extra["android_version"] = version
    else:
        flags = ("display_asleep", "yuu_foreground", "yuu_anr_dialog")
        for key in ("uptime_s", "load_1m", "available_mib"):
            value = data.get(key)
            if value is not None and (
                type(value) not in (int, float) or not 0 <= value < 1e12
            ):
                raise Failure("invalid_reply")
            extra[key] = value
        for key, choices in (
            ("yuu_usage_mode", ("allow", "ignore", "deny", "default", "foreground")),
            ("yuu_installer", ("unrecorded", "play", "shell")),
        ):
            value = data.get(key)
            if value is not None and value not in choices:
                raise Failure("invalid_reply")
            extra[key] = value
    for key in flags:
        if key not in data or (
            data[key] is not None and not isinstance(data[key], bool)
        ):
            raise Failure("invalid_reply")
        extra[key] = data[key]
    return extra


class Phone:
    def __init__(self, app: str = YUU, timeout: int = 20):
        self.app = app
        self.expected_game: str | None = None
        self.timeout = timeout
        self.effect: str | None = None
        self.viewport: tuple[int, int] | None = None

    def preflight(self) -> None:
        self.viewport = None
        status = diagnostics("status")
        if status.get("private") is not False:
            raise Failure("private")
        if (
            status.get("setup_required") is not False
            or status.get("booted") is not True
            or status.get("play_store") is not True
        ):
            raise Failure("not_ready")
        if self.app == YUU and status.get("yuu") is not True:
            raise Failure("not_installed")
        self.viewport = (
            parse_viewport(status["viewport"])
            if "viewport" in status
            else (WIDTH, HEIGHT)
        )

    def recent_game(self) -> dict[str, str]:
        # The controller checks private mode, device and version. Do not query
        # general status here. Its Android package filters match substrings.
        if self.app != YUU:
            raise Failure("wrong_app")
        response = read("recent-game")
        if not isinstance(response, dict):
            raise Failure("invalid_reply")
        state = response.get("state")
        if set(response) == {"state"} and state in (
            "none",
            "ambiguous",
            "unavailable",
            "device_locked",
        ):
            return {"state": state}
        name = response.get("package")
        if (
            set(response) != {"state", "package"}
            or state != "candidate"
            or not isinstance(name, str)
            or len(name) > 160
            or not re.fullmatch(r"[a-zA-Z]\w*(?:\.[a-zA-Z]\w*)+", name, re.ASCII)
            or name in (YUU, "com.android.vending", "com.google.android.gms")
            or name.startswith(("android.", "com.android.", "com.google.android.gms."))
        ):
            raise Failure("invalid_reply")
        return {"state": "candidate", "package": name}

    def game_count(self) -> dict[str, Any]:
        if self.app != YUU:
            raise Failure("wrong_app")
        data = read("play-count")
        if not isinstance(data, dict):
            raise Failure("invalid_reply")
        count = data.get("count")
        if type(count) is not int or not 0 <= count <= 32:
            raise Failure("invalid_reply")
        if count == 1 and set(data) == {"count", "only_package"}:
            name = validate_game_package(data["only_package"])
            if name in ("com.android", "com.google.android") or name.startswith(
                YUU + "."
            ):
                raise Failure("invalid_reply")
            return {"count": 1, "only_package": name}
        if count != 1 and set(data) == {"count"}:
            return {"count": count}
        raise Failure("invalid_reply")

    def installed_games(self) -> dict[str, Any]:
        if self.app != YUU:
            raise Failure("wrong_app")
        # Discovery is scoped to the verified Playtime activity on the phone.
        # Do not query or expose titles, installation times, UIDs or components.
        data = read("play-games")
        if not isinstance(data, dict):
            raise Failure("invalid_reply")
        if data == {"packages": []}:
            return {"packages": []}
        names = data.get("packages")
        if (
            set(data) != {"packages", "selection"}
            or not isinstance(names, list)
            or not 1 <= len(names) <= 32
        ):
            raise Failure("invalid_reply")
        packages = [validate_game_package(name) for name in names]
        if packages != sorted(set(packages)):
            raise Failure("invalid_reply")
        return {"packages": packages, "selection": validate_frame(data["selection"])}

    def resume_yuu(self, *, trusted_cover: bool = False) -> dict[str, bool]:
        self.preflight()
        if self.app != YUU or self.viewport != (1200, 2670):
            raise Failure("unsupported_device")
        # No foreground diagnostics before Android confirms the screen is clear.
        self.effect = "unknown"
        try:
            result = bridge.command(
                "resume-trusted-yuu" if trusted_cover else "resume-yuu"
            )
        except (bridge.ToolError, KeyError, TypeError, ValueError):
            raise Failure("check_before_retry") from None
        fields = {"woke", "state"}
        success = "verified_yuu" if trusted_cover else "awake"
        if trusted_cover:
            fields.add("cover_dismissed")
        if (
            not isinstance(result, dict)
            or set(result) != fields
            or type(result["woke"]) is not bool
            or type(result.get("cover_dismissed", False)) is not bool
            or (result.get("cover_dismissed") and result["state"] != success)
            or result["state"]
            not in (success, "check_display", "local_unlock_required")
        ):
            raise Failure("check_before_retry")
        self.effect = (
            "acknowledged" if result["woke"] or result.get("cover_dismissed") else None
        )
        if result["state"] != success:
            raise Failure(result["state"])
        if not trusted_cover:
            # Trusted resume already matched both task and public controls
            # while holding the same session lock as the wake request.
            screen = self.screen()
            if yuu_home(screen) == playtime(screen):
                raise Failure("need_yuu_home")
        return {key: result[key] for key in fields if key != "state"}

    def ready(self, *, wake: bool = False, launch: bool = False) -> dict[str, Any]:
        self.preflight()
        health = diagnostics("health")
        if health.get("yuu_anr_dialog") is True:
            raise Failure("not_responding")
        if wake:
            if health.get("display_asleep") is not True:
                raise Failure("sleep_unconfirmed")
        elif health.get("display_asleep") is not False:
            raise Failure("check_display")
        elif health.get("yuu_anr_dialog") is not False:
            raise Failure("check_foreground")
        elif (
            self.app == YUU and not launch and health.get("yuu_foreground") is not True
        ):
            raise Failure("wrong_app")
        return health

    def screen(self) -> Screen:
        if self.viewport is None:
            raise Failure("not_ready")
        return parse_screen(read("ui"), self.app, self.viewport)

    def wait(
        self, test: Callable[[Screen], bool], *, launching: bool = False
    ) -> Screen:
        # Poll only reads. Each individual RPC has its own bridge timeout.
        deadline = time.monotonic() + self.timeout
        while not self.timeout or time.monotonic() < deadline:
            try:
                # An acknowledged launch can leave the launcher in front. Poll
                # diagnostics first so we never inspect it as if it were yuu.
                if launching:
                    health = diagnostics("health")
                    if health["yuu_anr_dialog"] is True:
                        raise Failure("not_responding")
                    if health["display_asleep"] is not False:
                        raise Failure("check_display")
                    if (
                        health["yuu_foreground"] is not True
                        or health["yuu_anr_dialog"] is not False
                    ):
                        raise Failure("transition")
                    if self.timeout and time.monotonic() >= deadline:
                        raise Failure("timeout")
                screen = self.screen()
                if test(screen):
                    return screen
            except Failure as err:
                if str(err) != "transition":
                    raise
            remaining = deadline - time.monotonic()
            if not self.timeout or remaining <= 0:
                break
            time.sleep(min(0.5, remaining))
        raise Failure("timeout")

    def send(self, action: str, *args: str | int) -> None:
        self.effect = "unknown"
        try:
            result = bridge.command(action, *args)
        except (bridge.ToolError, KeyError, TypeError, ValueError):
            raise Failure("check_before_retry") from None
        if not isinstance(result, dict):
            raise Failure("check_before_retry")
        if action == "yuu":
            # The bridge samples focus right after am start. Even a named
            # launcher here is only an acknowledgement. Verify in wait().
            focus = result.get("foreground")
            if (
                result.get("requested") != "yuu"
                or not isinstance(focus, str)
                or len(focus) > 255
                or (
                    focus not in ("unknown", "android") and not PACKAGE.fullmatch(focus)
                )
            ):
                raise Failure("launch_unverified")
        elif result.get("ok") is not True or len(result) != 1:
            raise Failure("check_before_retry")
        self.effect = "acknowledged"

    def game_status(self) -> dict[str, Any]:
        status = parse_game_status(read("game-status"))
        if (
            self.expected_game is not None
            and status["state"] == "ready"
            and status["package"] != self.expected_game
        ):
            raise Failure("wrong_game")
        return status

    def require_game(self) -> dict[str, Any]:
        status = self.game_status()
        if status["state"] != "ready":
            raise Failure(status["state"])
        return status

    def game_diagnose(self) -> dict[str, str]:
        raw = read("game-diagnose")
        if not isinstance(raw, dict) or set(raw) != {"check"}:
            raise Failure("invalid_reply")
        code = raw["check"]
        if not isinstance(code, str) or code not in GAME_CHECKS:
            raise Failure("invalid_reply")
        return {"check": code}

    def _game_frame(self, *, preflight: bool) -> tuple[dict[str, Any], bytes]:
        status = self.require_game()
        package = status["package"]
        if preflight:
            self._check_controls(package)
        return parse_game_screen(
            read("game-screen", package), package, status["width"], status["height"]
        )

    def game_screenshot(self, output: str) -> dict[str, Any]:
        path, filename = normalize_output(output)
        check_output_new(path)
        meta, data = self._game_frame(preflight=False)
        write_new_file(path, data)
        return {**meta, "filename": filename}

    def game_observe(self, deliver: Callable[[dict[str, Any]], None]) -> None:
        if self.expected_game is None:
            raise Failure("expected_game_required")
        # Pin both reads to one verified identity. A changed app, size or
        # refusal leaves no local image. Never retry a capture or send input.
        meta, data = self._game_frame(preflight=True)
        try:
            folder = Path(mkdtemp(prefix="android-game-", dir="/dev/shm"))
        except OSError:
            raise Failure("invalid_output") from None
        path = folder / "game.png"
        try:
            write_new_file(
                path, data, deliver=lambda: deliver({**meta, "path": str(path)})
            )
        except BaseException:
            try:
                folder.rmdir()
            except OSError:
                raise Failure("check_partial_output") from None
            raise

    def _check_controls(self, package: str, *, explain: bool = False) -> dict[str, str]:
        options = ("explain",) if explain else ()
        check = parse_game_preflight(
            read("game-preflight", package, *options), explain=explain
        )
        if check != "controls_clear":
            raise PreflightRefused(check)
        return {"check": check}

    def game_preflight(self, *, explain: bool = False) -> dict[str, str]:
        if explain and self.expected_game is None:
            raise Failure("expected_game_required")
        return self._check_controls(self.require_game()["package"], explain=explain)

    def game_keep_awake(self, seconds: int) -> dict[str, int]:
        package = self.require_game()["package"]
        deadline = time.monotonic() + seconds
        until_ms = time.time_ns() // 1_000_000 + seconds * 1000
        signals = 0
        while (now := time.monotonic()) < deadline:
            self.send("game-activity", package, until_ms)
            signals += 1
            delay = min(now + 15, deadline) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        return {"signals": signals}

    def tap(
        self,
        before: Screen,
        text: str | None,
        rid: str | None,
        *,
        dry_run: bool = False,
        expect: str | None = None,
    ) -> Node:
        target = before.target(text, rid)
        if expect and before.has(expect):
            raise Failure("already_visible")
        if not dry_run:
            # Narrow the UI race without assuming an old index still means the same thing.
            fresh = self.screen()
            if fresh.target(text, rid) != target or playtime(before) != playtime(fresh):
                raise Failure("changed_target")
            if expect and fresh.has(expect):
                raise Failure("already_visible")
            left, top, right, bottom = target.bounds
            self.send("tap", (left + right) // 2, (top + bottom) // 2)
            if expect:
                self.wait(lambda s: s.has(expect))
        return target

    def open_yuu(self) -> Screen:
        health = self.ready(launch=True)
        if health.get("yuu_foreground") is not True:
            if health.get("yuu_foreground") is not False:
                raise Failure("check_foreground")
            uptime, load = health.get("uptime_s"), health.get("load_1m")
            if uptime is None or load is None or (uptime < 300 and load > 2):
                raise Failure("boot_busy")
            self.send("yuu")
            return self.wait(lambda s: bool(s.nodes), launching=True)
        return self.wait(lambda s: bool(s.nodes))

    def games(self, active: bool) -> dict[str, Any]:
        screen = self.open_yuu()
        # A cold start can surface a splash screen before the home tile appears.
        if self.effect and not (yuu_home(screen) or screen.has("Playtime")):
            screen = self.wait(lambda s: yuu_home(s) or s.has("Playtime"))
        if yuu_home(screen):
            self.tap(screen, "yuu 玩樂", SERVICE_ID)
            screen = self.wait(playtime)
        elif screen.has("Playtime") and not playtime(screen):
            screen = self.wait(playtime)
        if not playtime(screen):
            raise Failure("need_yuu_home")
        tab = "active" if active else "catalog"
        if empty_tab(screen) != tab:
            title, rid = (
                ("進行中", "simple-tab-1") if active else ("應用程式", "simple-tab-0")
            )
            self.tap(screen, title, rid)

            def observed(view: Screen) -> bool:
                if not playtime(view):
                    return False
                empty = empty_tab(view)
                if empty:
                    return empty == tab
                # The Seeker can filter every card. The tab strip alone permits
                # only an unverified "inspect" result, even while content loads.
                return view.viewport == (1200, 2670) or content(view)

            screen = self.wait(observed)
        if empty_tab(screen) == tab:
            return {"tab": tab, "state": "empty"}
        # No verified game-card schema yet. Never infer eligibility from a missing banner.
        return {"requested_tab": tab, "tab_verified": False, "state": "inspect"}


def yuu_home(screen: Screen) -> bool:
    return screen.has("主頁") and screen.has("yuu 玩樂", SERVICE_ID)


def playtime(screen: Screen) -> bool:
    return (
        screen.has("Playtime")
        and screen.has("應用程式", "simple-tab-0")
        and screen.has("進行中", "simple-tab-1")
    )


def empty_tab(screen: Screen) -> str | None:
    catalog = screen.has("noCampaignsImage") and any(
        n.text.startswith("目前沒有符合您玩的遊戲") for n in screen.nodes
    )
    active = screen.has("準備好賺取了嗎？") and screen.has("打開目錄")
    if screen.truncated or (catalog and active):
        raise Failure("unverified_playtime")
    if catalog:
        return "catalog"
    if active:
        return "active"
    return None


def content(screen: Screen) -> bool:
    return any(
        n.clickable
        and n.enabled
        and (n.text or n.desc)
        and not n.rid.startswith("simple-tab-")
        and not {"關閉", "Close", "Playtime"}.intersection((n.text, n.desc))
        for n in screen.nodes
    )
