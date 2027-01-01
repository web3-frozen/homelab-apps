"""Short-lived, owner-only Android display. No remote text, shell or file API."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import mmap
import os
import re
import secrets
import select
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # -I -S, only the read-only application mount
import control as phone

HOST = phone.OPERATOR
ORIGIN = "https://" + HOST
AUTH = "auth.dummysui.monster"
CALLBACK = ORIGIN + "/auth/callback"
CLIENT = "android-operator"
COOKIE = "__Host-operator"
TLS = Path("/viewer-tls")
WINDOW, IDLE, LIFETIME = 300, 180, 900
WIDTH, HEIGHT = 540, 960
FRAME = WIDTH * HEIGHT * 3
HEADER = struct.pack("<5I", FRAME + 16, WIDTH, HEIGHT, WIDTH * 3, 3)
FRAME_INTERVAL = 1 / 20
CAPTURE_SECONDS = 120
CAPTURE_EXPIRED = 124  # Android toybox timeout, propagated by ADB shell v2
# ADB gives its shell an isolated process group and sends only that shell
# SIGHUP on disconnect. Keep both helpers in that group. An interruptible
# wait lets the shell retire its own group immediately, even before a frame.
# This fixed program must never include request, browser or device data.
CAPTURE_COMMAND = (
    "trap 'kill -TERM -- -$$' HUP; "
    f"timeout --foreground -k 5 -s HUP {CAPTURE_SECONDS} "
    f"screenrecord --output-format=frames --size {WIDTH}x{HEIGHT} - "
    '& child=$!; wait "$child"; exit $?'
)
STREAM_BYTES_PER_SECOND = 4_000_000
WRITE_TIMEOUT = 0.75
FIRST_FRAME_TIMEOUT = 2.0
RAW_SIZE = 16 + 720 * 1280 * 4
PHYSICAL_WIDTH, PHYSICAL_HEIGHT = 1200, 2670
PHYSICAL_STREAM_WIDTH, PHYSICAL_STREAM_HEIGHT = 400, 890
PHYSICAL_FRAME = PHYSICAL_STREAM_WIDTH * PHYSICAL_STREAM_HEIGHT * 3
PHYSICAL_RAW_SIZE = 16 + PHYSICAL_WIDTH * PHYSICAL_HEIGHT * 4
PHYSICAL_BACKEND = "seeker"


class Denied(Exception):
    """Report only a fixed response. No request URLs, content, tokens or UI logs."""


def require(condition: object) -> None:
    if not condition:
        raise Denied


def physical() -> bool:
    return bool(phone.PHYSICAL)


def require_operator_screen() -> phone.Surface | None:
    # The physical device guard is required under the same lock as capture and
    # every frame write. Missing/false guards fail closed.
    if not physical():
        return None
    surface = phone.require_operator_screen()
    if not surface:
        raise phone.Refused("Operator screen is not available.")
    return surface


def home(until: float) -> None:
    require_operator_screen()
    require(time.monotonic() < until)
    phone.gesture("home", [])


def display_rgb(raw: bytearray) -> bytearray:
    """Scale Android 16 screencap RGBA8888 to the existing 540 x 960 RGB stream."""
    require(len(raw) == RAW_SIZE and struct.unpack_from("<3I", raw) == (720, 1280, 1))
    result = bytearray(FRAME)
    src, dst = memoryview(raw)[16:], memoryview(result)
    # Take three of every four pixels in each dimension, dropping alpha.
    for y in range(HEIGHT):
        source = (4 * y + 2) // 3 * 720 * 4
        line = src[source : source + 720 * 4]
        out = dst[y * WIDTH * 3 : (y + 1) * WIDTH * 3]
        for column, pixel in enumerate((0, 2, 3)):
            for channel in range(3):
                out[3 * column + channel :: 9] = line[4 * pixel + channel :: 16]
    return result


def display_physical_rgb(raw: bytearray) -> bytearray:
    """Scale native portrait 1200 x 2670 RGBA8888 to a 400 x 890 RGB stream."""
    require(
        len(raw) == PHYSICAL_RAW_SIZE
        and struct.unpack_from("<3I", raw) == (PHYSICAL_WIDTH, PHYSICAL_HEIGHT, 1)
    )
    result = bytearray(PHYSICAL_FRAME)
    src, dst = memoryview(raw)[16:], memoryview(result)
    # Take every third pixel in each dimension, dropping alpha.
    for y in range(PHYSICAL_STREAM_HEIGHT):
        source = 3 * y * PHYSICAL_WIDTH * 4
        line = src[source : source + PHYSICAL_WIDTH * 4]
        out = dst[y * PHYSICAL_STREAM_WIDTH * 3 : (y + 1) * PHYSICAL_STREAM_WIDTH * 3]
        for channel in range(3):
            out[channel::3] = line[channel::12]
    return result


def request_auth(
    method: str, path: str, headers: dict[str, str], body: str | None = None
) -> dict[str, Any]:
    # The token and profile endpoints are fixed. No redirects, proxies, caller
    # credentials or JWTs from the browser. Always validate TLS and hostname.
    conn = http.client.HTTPSConnection(
        AUTH, timeout=8, context=ssl.create_default_context()
    )
    try:
        conn.request(
            method,
            "/application/o/" + path,
            body=body,
            headers={
                "User-Agent": "Android-operator/1",
                "Accept": "application/json",
                **headers,
            },
        )
        result = conn.getresponse()
        require(
            result.status == 200
            and result.headers.get_content_type() == "application/json"
        )
        raw = result.read(65537)
        require(len(raw) <= 65536)
        data = json.loads(raw)
        require(isinstance(data, dict))
        return data
    finally:
        conn.close()


def authorize(code: str, verifier: str) -> None:
    # OAuth authorization code + S256 PKCE. The decision comes from the
    # provider's protected UserInfo endpoint, never unverified ID token claims.
    data = request_auth(
        "POST",
        "token/",
        {"Content-Type": "application/x-www-form-urlencoded"},
        urllib.parse.urlencode(
            {
                "client_id": CLIENT,
                "grant_type": "authorization_code",
                "redirect_uri": CALLBACK,
                "code_verifier": verifier,
                "code": code,
            }
        ),
    )
    token = data.get("access_token")
    if not isinstance(token, str) or not re.fullmatch(
        r"[a-zA-Z0-9._~-]{20,16384}", token
    ):
        raise Denied
    require(str(data.get("token_type")).lower() == "bearer")
    user = request_auth("GET", "userinfo/", {"Authorization": "Bearer " + token})
    groups = user.get("groups")
    require(
        user.get("sub")
        and user.get("preferred_username") == "akadmin"
        and isinstance(groups, list)
        and "android-operators" in groups
    )


def pending() -> int:
    try:
        generation = (phone.WEB / "pending").stat().st_mtime_ns
    except FileNotFoundError:
        return 0
    if (
        0 <= time.time_ns() - generation < WINDOW * 1_000_000_000
        and (phone.STATE / "private").exists()
        and not (phone.STATE / "login").exists()
        and not phone.SETUP.is_socket()
    ):
        return generation
    return 0


class Handoff(NamedTuple):
    tab: str
    confirmation: str
    expires: float


class Session:
    """One browser per phone. Operations run under the same lock as MCP and scrcpy."""

    def __init__(self) -> None:
        self.flows: dict[str, tuple[int, str, str]] = {}
        self.owner = ""
        self.tab = ""
        self.draining_tab = ""
        self.handoff: Handoff | None = None
        self.picture: tuple[str, phone.Surface] | None = None
        self.expires = self.idle = 0.0
        self.streaming = threading.Lock()

    def begin(self, existing: str = "") -> tuple[str, str]:
        self.expire()
        generation = pending()
        require(generation and not self.owner)
        self.flows = {k: v for k, v in self.flows.items() if v[0] == generation}
        if existing in self.flows:
            nonce = existing
            _, state, verifier = self.flows[nonce]
        else:
            if len(self.flows) >= 8:
                del self.flows[next(iter(self.flows))]
            nonce, state, verifier = (secrets.token_urlsafe(32) for _ in range(3))
            self.flows[nonce] = (generation, state, verifier)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        query = urllib.parse.urlencode(
            {
                "client_id": CLIENT,
                "response_type": "code",
                "response_mode": "form_post",
                "redirect_uri": CALLBACK,
                "scope": "openid profile",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        return nonce, "https://" + AUTH + "/application/o/authorize/?" + query

    def authenticate(self, nonce: str, form: bytes) -> str:
        fields = urllib.parse.parse_qs(
            form.decode("ascii"), strict_parsing=True, max_num_fields=4
        )
        require(
            set(fields) == {"code", "state"}
            and all(len(v) == 1 for v in fields.values())
        )
        with phone.locked():
            flow = self.flows.pop(nonce, None)
            if not flow:
                raise Denied
            generation, state, verifier = flow
            require(
                pending() == generation
                and secrets.compare_digest(state, fields["state"][0])
            )
        authorize(fields["code"][0], verifier)
        with phone.locked():
            require(not self.owner and pending() == generation)
            active = phone.WEB / "active"
            if active.exists():
                # The previous owner was revoked but tmpfs cleanup failed.
                # Only a fresh, verified login can reclaim this orphan.
                self.finish(expired=True)
                require(pending() == generation)
            active.touch(mode=0o600, exist_ok=False)
            (phone.WEB / "pending").unlink()
            self.flows.clear()
            self.owner = secrets.token_urlsafe(32)
            self.expires = time.monotonic() + LIFETIME
            self.idle = time.monotonic() + IDLE
            return self.owner

    def check(self, cookie: str) -> None:
        self.expire()
        require(
            self.owner
            and secrets.compare_digest(cookie, self.owner)
            and (phone.WEB / "active").exists()
            and (phone.STATE / "private").exists()
            and not (phone.STATE / "login").exists()
            and not phone.SETUP.is_socket()
        )

    def expire(self) -> None:
        if self.owner and time.monotonic() >= min(self.idle, self.expires):
            # Authentication consumed the old request. Preserve any newer
            # terminal launch across an idle timeout, never a browser grant.
            self.finish(expired=True)

    def finish(self, *, expired: bool = False, release_by: float | None = None) -> None:
        # A dropped tab, a timeout and a sidecar restart must all fail closed.
        private, active = phone.STATE / "private", phone.WEB / "active"
        private.touch(mode=0o600)
        self.owner = ""
        self.tab = ""
        self.draining_tab = ""
        self.picture = None
        self.discard_handoff()
        self.flows.clear()
        if not expired:
            (phone.WEB / "pending").unlink(missing_ok=True)
        if release_by is None:
            active.unlink(missing_ok=True)
            return
        # A zero byte on the PVC keeps control paused across process exits,
        # slow unlinks and failed rollbacks. Prepare and fault in the page
        # before the deadline check so no directory operation commits consent.
        releasing = phone.STATE / "releasing"
        try:
            fd = os.open(releasing, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        except OSError:
            # The persistent private marker has not been removed.
            active.unlink(missing_ok=True)
            raise
        try:
            os.ftruncate(fd, 1)
            with mmap.mmap(fd, 1, access=mmap.ACCESS_WRITE) as gate:
                gate[0] = 0
                os.fsync(fd)
                directory = os.open(phone.STATE, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                require(time.monotonic() < release_by)
                private.unlink()
                require(time.monotonic() < release_by)
                active.unlink()
                gate[0] = 0
                require(time.monotonic() < release_by)
                # This in-memory decision is the grant. The controller
                # consumes it under the same lock on its first request.
                gate[0] = 1
        except (Denied, OSError):
            active.unlink(missing_ok=True)
            releasing.replace(private)
            raise
        finally:
            os.close(fd)

    def discard_handoff(self) -> None:
        self.handoff = None
        (phone.WEB / "confirming").unlink(missing_ok=True)

    def action(
        self, cookie: str, tab: str, args: Any
    ) -> dict[str, bool] | dict[str, str]:
        self.check(cookie)
        require(tab and isinstance(args, list) and args and isinstance(args[0], str))
        # The owner may be unable to stream. Reserve only the consent dialog,
        # never a display, input rights or extra session time. The marker is
        # shared with control.py so a new pause can cancel an outstanding offer.
        if self.handoff and (
            time.monotonic() >= self.handoff.expires
            or not (phone.WEB / "confirming").exists()
        ):
            self.discard_handoff()
        require(not self.handoff or self.handoff.tab == tab)
        if args in (["close"], ["prepare-resume"]):
            # A reload has a new tab ID. The authenticated owner can recover
            # a dead display, but cannot take over a different live tab.
            require(
                not self.streaming.locked() or tab == (self.tab or self.draining_tab)
            )
        if args == ["close"]:
            self.finish()
            return {"private": True}
        if args == ["prepare-resume"]:
            # Keep the draining capture's owner for close/cancel only.
            if self.tab:
                self.draining_tab = self.tab
            self.tab = ""  # revoke display and input, including queued frames
            self.picture = None
            (phone.WEB / "confirming").touch(mode=0o600)
            self.handoff = Handoff(
                tab, secrets.token_urlsafe(24), time.monotonic() + 60
            )
            return {"confirmation": self.handoff.confirmation}
        if args[0] in ("cancel-resume", "resume"):
            offer = self.handoff
            if not offer:
                raise Denied
            require(
                len(args) == 2
                and isinstance(args[1], str)
                and args[1].isascii()
                and secrets.compare_digest(args[1], offer.confirmation)
            )
            self.discard_handoff()
            if args[0] == "cancel-resume":
                return {"cancelled": True}
            return self.resume(cookie, offer.expires)
        # A late connect must not invalidate a visible confirmation.
        require(not self.handoff)
        if args[0] == "ready":
            # A manual reconnect may outlast an emulator restart. Do not
            # claim a tab, wake the device or extend either session deadline.
            require(args == ["ready"] and tab and (not self.tab or self.tab == tab))
            ready = (
                not self.streaming.locked()
                and phone.adb(
                    "shell", "getprop", "sys.boot_completed", timeout=3
                ).strip()
                == b"1"
            )
            return {"ready": ready}
        if args == ["connect"]:
            require(not self.streaming.locked())
            self.picture = None
            if physical():
                # A physical phone is already unlocked by the operator. Never
                # wake it, change its keyboard or any other device setting.
                require_operator_screen()
                installed = phone.installed(phone.YUU)
            else:
                phone.gesture("wake", [])
                # This AVD has a hardware keyboard. Enable Android's soft keyboard
                # so credentials never pass through an input-text or clipboard API.
                phone.adb(
                    "shell",
                    "settings",
                    "put",
                    "secure",
                    "show_ime_with_hard_keyboard",
                    "1",
                )
                installed = phone.installed(phone.YUU)
            self.check(cookie)
            self.tab = tab
            self.draining_tab = ""
            return {"yuu": installed}
        require(self.tab == tab)
        self.idle = time.monotonic() + IDLE
        until = min(self.idle, self.expires)
        if args in (["store"], ["yuu"]):
            self.picture = None
            result = (
                phone.launch(args[0], until=until)
                if physical()
                else phone.launch(args[0])
            )
            return {"ok": args == ["store"] or result["foreground"] == phone.YUU}
        if args in (["yuu-apk"], ["yuu-status"]):
            require(not physical())
            if args == ["yuu-apk"]:
                return phone.install_yuu_apk()
            return phone.yuu_status()
        if args[0] == "home" and physical():
            require(args == ["home"])
            self.picture = None
            home(until)
            return {"ok": True}
        if physical():
            require(args[0] in ("tap", "swipe", "back"))
            # The opaque reference is part of the frame the owner actually
            # painted. It never contains an Android window name or account data.
            if self.picture is None:
                raise Denied
            reference, surface = self.picture
            require(len(args) > 1 and args[-1] == reference)
            require(surface[0].partition("/")[0] == phone.YUU)
            return phone.gesture(args[0], args[1:-1], expected=surface, until=until)
        return phone.gesture(args[0], args[1:])

    def resume(self, cookie: str, expires: float) -> dict[str, bool]:
        # Never grant from an app or a sign-in screen. Home runs at most once.
        require(time.monotonic() < min(expires, self.expires, self.idle))
        home(min(expires, self.expires, self.idle))
        deadline = min(expires, self.expires, self.idle, time.monotonic() + 6)
        for attempt in range(12):
            time.sleep(0.25)
            require(time.monotonic() < deadline)
            try:
                window = (
                    phone.require_operator_screen()[0]
                    if physical()
                    else phone.foreground()
                )
                package = window.partition("/")[0]
                at_home = (
                    phone.physical_home(window)
                    if physical()
                    else package
                    in {
                        "com.google.android.apps.nexuslauncher",
                        "com.android.launcher3",
                    }
                )
            except phone.Refused:
                # Focus can be absent while the launcher starts.
                if attempt == 11:
                    raise
                continue
            if at_home:
                self.check(cookie)
                require(time.monotonic() < deadline)
                self.finish(release_by=deadline)
                return {"private": False}
        raise Denied


session = Session()


def render_page() -> bytes:
    # Static geometry and copy are selected by the server from its own
    # backend flag. Nothing in the request can choose dimensions or controls.
    if physical():
        values = {
            "TITLE": "Seeker",
            "MODEL": "SEEKER",
            "BACKEND": PHYSICAL_BACKEND,
            "BODY_CLASS": "physical",
            "CANVAS_WIDTH": str(PHYSICAL_STREAM_WIDTH),
            "CANVAS_HEIGHT": str(PHYSICAL_STREAM_HEIGHT),
            "TOUCH_WIDTH": str(PHYSICAL_WIDTH),
            "TOUCH_HEIGHT": str(PHYSICAL_HEIGHT),
            "INTRO": "請先在 Seeker 解鎖，保持直向並返回主畫面。用下方按鈕開啟 yuu 或商店頁，只可在 yuu 點按和滑動。請在手機上確認商店操作。",
            "PACKAGE_CONTROLS": "",
            "WAKE_CONTROL": "",
            "HANDOFF_WARNING": "確認後，Seeker 會返回主畫面。Agent 可查看裝置狀態、開啟 yuu，並按篩選後的選項前往「yuu 玩樂」。請先在手機完成登入及驗證。",
        }
    else:
        values = {
            "TITLE": "Android 16",
            "MODEL": "ANDROID 16",
            "BACKEND": "emulator",
            "BODY_CLASS": "",
            "CANVAS_WIDTH": str(WIDTH),
            "CANVAS_HEIGHT": str(HEIGHT),
            "TOUCH_WIDTH": "720",
            "TOUCH_HEIGHT": "1280",
            "WAKE_CONTROL": '<button data-action="wake">喚醒</button>',
            "HANDOFF_WARNING": "確認後，手機會返回 Android 主畫面。Agent 將可以查看和操作手機，包括 App 顯示的個人資料。請先完成登入及驗證。",
            "INTRO": "點按或滑動手機畫面。可直接安裝已核對發行商簽名的 yuu HK &amp; Macau，或使用 Google Play。",
            "PACKAGE_CONTROLS": (
                '        <div class="buttons" id="package" hidden>\n'
                '          <button id="install" class="primary">安裝 yuu 4.40.1 APK</button>\n'
                "        </div>"
            ),
        }
    html = (ROOT / "viewer.html").read_text(encoding="utf-8")
    for key, value in values.items():
        html = html.replace("{{" + key + "}}", value)
    require("{{" not in html)
    return html.encode()


def snapshot_delay(sent: float, size: int) -> float:
    # Reuse the last operator activity time. A reconnect or a capture must
    # never extend the idle deadline. Keep the lower idle rate on the VM.
    with phone.locked():
        recent_activity = sent < session.idle - IDLE + 3.0
    interval = 1 / 6 if recent_activity else 1 / 4
    return max(interval, size / STREAM_BYTES_PER_SECOND)


class Viewer(BaseHTTPRequestHandler):
    capture_focus: phone.Surface | None = None

    def log_message(self, format: str, *args: Any) -> None:
        # BaseHTTPRequestHandler logs the request line, including any query.
        return

    def header(self, name: str) -> str:
        values = self.headers.get_all(name, [])
        require(len(values) == 1)
        return values[0]

    def cookie(self) -> str:
        require(len(self.headers.get_all("Cookie", [])) <= 1)
        values = [
            part.strip().partition("=")[2]
            for part in self.headers.get("Cookie", "").split(";")
            if part.strip().startswith(COOKIE + "=")
        ]
        if not values:
            return ""
        require(len(values) == 1 and re.fullmatch(r"[\w-]{43}", values[0], re.ASCII))
        return values[0]

    def respond(
        self,
        status: int,
        data: bytes = b"",
        kind: str = "text/plain; charset=utf-8",
        cookie: str | None = None,
        location: str | None = None,
    ) -> None:
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if kind != "text/event-stream":
            self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, no-store, no-transform")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
        )
        # A no-referrer document would send Origin: null on same-origin POSTs.
        self.send_header("Referrer-Policy", "strict-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if cookie is not None:
            age = LIFETIME if cookie else 0
            self.send_header(
                "Set-Cookie",
                f"{COOKIE}={cookie}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Strict",
            )
        if location:
            self.send_header("Location", location)
        self.end_headers()
        if data and self.command != "HEAD":
            self.wfile.write(data)

    def serve(self) -> None:
        self.started = False
        try:
            require(
                self.header("Host") == HOST
                and self.header("CF-Connecting-IP") == "221.124.77.37"
            )
            require(
                "Transfer-Encoding" not in self.headers
                and "Authorization" not in self.headers
            )
            if self.command == "HEAD":
                # This readiness check has no device access or user state.
                # It goes through the same address restrictions and verified
                # TLS hop as the browser and checks the public OAuth metadata.
                require(self.path == "/")
                issuer = f"https://{AUTH}/application/o/"
                metadata = request_auth(
                    "GET", CLIENT + "/.well-known/openid-configuration", {}
                )
                require(
                    all(
                        metadata.get(key) == issuer + suffix
                        for key, suffix in {
                            "issuer": CLIENT + "/",
                            "authorization_endpoint": "authorize/",
                            "token_endpoint": "token/",
                            "userinfo_endpoint": "userinfo/",
                        }.items()
                    )
                )
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Android-Viewer", "ready")
                self.end_headers()
                return
            if self.command == "GET":
                self.page()
                return
            size = int(self.header("Content-Length"))
            require(0 < size <= 4096)
            data = self.rfile.read(size)
            require(len(data) == size)
            origin = self.header("Origin")
            if self.path == "/auth/callback":
                # With Django's same-origin referrer policy, browsers can
                # redact the IdP's form Origin. Only admit that case for an
                # actual same-site document navigation. This is still bound
                # to a one-use browser cookie, state, PKCE and owner profile.
                from_provider = origin == "https://" + AUTH
                if origin == "null":
                    from_provider = (
                        self.header("Sec-Fetch-Site") == "same-site"
                        and self.header("Sec-Fetch-Mode") == "navigate"
                        and self.header("Sec-Fetch-Dest") == "document"
                    )
                require(
                    from_provider
                    and self.headers.get_content_type()
                    == "application/x-www-form-urlencoded"
                )
                owner = session.authenticate(self.cookie(), data)
                self.respond(303, cookie=owner, location="/")
                return
            require(
                origin == ORIGIN
                and self.header("X-Android-Operator") == "1"
                and self.headers.get_content_type() == "application/json"
            )
            cookie = self.cookie()
            tab = self.header("X-Android-Tab")
            require(re.fullmatch(r"[a-f0-9]{32}", tab))
            if self.path == "/video":
                with phone.locked():
                    session.check(cookie)
                    require(
                        data == b"[]"
                        and tab == session.tab
                        and session.streaming.acquire(blocking=False)
                    )
                try:
                    self.video(cookie)
                finally:
                    session.streaming.release()
                return
            require(self.path == "/action")
            with phone.locked():
                args = json.loads(data)
                result = session.action(cookie, tab, args)
                self.respond(
                    200,
                    json.dumps(result).encode(),
                    "application/json",
                    cookie="" if "private" in result else None,
                )
        except (Denied, ValueError, RecursionError, TypeError):
            if not self.started:
                self.respond(
                    403,
                    "連線未獲授權或已逾時。請在 T3 終端重新執行 bash scripts/android-session.sh login。".encode(),
                )
        except (
            OSError,
            http.client.HTTPException,
            phone.Refused,
            subprocess.SubprocessError,
        ):
            if not self.started:
                self.respond(503, "無法連接手機或 Authentik。請稍後再試。".encode())

    do_GET = serve
    do_HEAD = serve
    do_POST = serve

    def page(self) -> None:
        require(self.path in ("/", "/viewer.js"))
        with phone.locked():
            session.expire()
            if self.path == "/" and not session.owner:
                if not pending():
                    self.respond(
                        403,
                        "請先在 T3 終端執行 bash scripts/android-session.sh login，再於五分鐘內重新開啟本頁。".encode(),
                    )
                    return
                nonce, url = session.begin(self.cookie())
                self.respond(303, cookie=nonce, location=url)
                return
            session.check(self.cookie())
            if self.path == "/":
                self.respond(200, render_page(), "text/html; charset=utf-8")
            else:
                self.respond(
                    200,
                    (ROOT / "viewer.js").read_bytes(),
                    "text/javascript; charset=utf-8",
                )

    def send_event(
        self, cookie: str, event: bytes, *, until: float | None = None
    ) -> bool:
        # Revocation must cover the last byte sent. A stalled stream must
        # also release the device lock promptly for input or operator exit.
        with phone.locked():
            session.check(cookie)
            require(session.tab)
            if until is not None and time.monotonic() >= until:
                return False
            if physical() and event.startswith(b"data:"):
                current = require_operator_screen()
                # Never deliver the old frame across a launch or activity
                # change. Retain the stream for the next authorized frame.
                if current != self.capture_focus:
                    session.picture = None
                    event = b": view changed\n\n"
                elif current is not None:
                    if session.picture is None or session.picture[1] != current:
                        session.picture = (secrets.token_hex(8), current)
                    event = (
                        b"data:" + session.picture[0].encode("ascii") + b"," + event[5:]
                    )
                # The device check can outlast either deadline.
                session.check(cookie)
                require(session.tab)
                if until is not None and time.monotonic() >= until:
                    return False
            timeout = self.connection.gettimeout()
            try:
                self.connection.settimeout(WRITE_TIMEOUT)
                self.wfile.write(event)
                return True
            finally:
                self.connection.settimeout(timeout)

    @contextmanager
    def capture(self, cookie: str, *args: str) -> Iterator[subprocess.Popen[bytes]]:
        # Only the two fixed calls below can start a capture. No files, shared
        # cache or history. Recheck ownership both at launch and at each write.
        with phone.locked():
            session.check(cookie)
            require(session.tab)
            self.capture_focus = require_operator_screen()
            proc = subprocess.Popen(
                [
                    *phone.adb_prefix(),
                    # The pinned platform-tools and API 36 support shell v2.
                    # -T keeps binary stdout intact and propagates Android's
                    # process status, unlike exec-out on transport EOF.
                    "shell",
                    "-T",
                    *args,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        try:
            yield proc
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            if proc.stdout:
                proc.stdout.close()

    def snapshots(self, cookie: str, expires: float) -> None:
        # A renderer can start screenrecord but never produce its first frame.
        # Use the normal Android display API, retaining secure-window masking.
        delivered = False
        next_write = 0.0
        previous_latency = 0.05
        physical_mode = physical()
        raw_size = PHYSICAL_RAW_SIZE if physical_mode else RAW_SIZE
        while time.monotonic() < expires:
            start = time.monotonic()
            if delivered and expires - start < 0.5:
                time.sleep(max(0.0, expires - start))
                break
            raw = bytearray()
            with self.capture(cookie, "screencap") as proc:
                assert proc.stdout is not None
                fd = proc.stdout.fileno()
                # Waiting for the device lock is not capture time. If an
                # action delays a heartbeat, drain a ready pipe before timing
                # out. raw_size also bounds the total bytes we can drain.
                deadline = time.monotonic() + 30
                heartbeat = time.monotonic() + 2
                while True:
                    ready, _, _ = select.select([fd], [], [], 1.0)
                    now = time.monotonic()
                    require(ready or now < deadline)
                    if now >= heartbeat:
                        self.send_event(cookie, b": live\n\n")
                        heartbeat = now + 2
                    if ready:
                        chunk = os.read(fd, min(65536, raw_size + 1 - len(raw)))
                        if not chunk:
                            break
                        raw.extend(chunk)
                        require(len(raw) <= raw_size)
                require(proc.wait(timeout=3) == 0)
            # Validate an in-flight final capture through completion. Do not
            # send its pixels if the stream ended while Android was working.
            if physical_mode:
                rgb = display_physical_rgb(raw)
            else:
                rgb = display_rgb(raw)
            if time.monotonic() >= expires:
                break
            packet = base64.b64encode(zlib.compress(rgb, 1))
            prepared = time.monotonic()
            # A slow capture can be followed by a much faster one. Pace the
            # writes too, outside the device lock. send_event rechecks access.
            if (wait := min(next_write, expires) - prepared) > 0:
                time.sleep(wait)
            if not self.send_event(cookie, b"data:" + packet + b"\n\n", until=expires):
                break
            delivered = True
            sent = time.monotonic()
            next_write = sent + snapshot_delay(sent, len(packet))
            # Start just in time for the next write. Use the faster of two
            # samples so one slow capture does not queue a stale frame.
            latency = prepared - start
            begin = next_write - min(latency, previous_latency)
            previous_latency = latency
            time.sleep(max(0.0, min(begin, expires) - time.monotonic()))
        if delivered:
            self.send_event(cookie, b": capture-expired\n\n")

    def video(self, cookie: str) -> None:
        # The Android 16 RGB frame loop does not consult the screenrecord
        # encoder's --time-limit. Bound it in Android.
        expires = time.monotonic() + CAPTURE_SECONDS
        if physical():
            # A physical Seeker uses only bounded screencap snapshots. Never
            # launch screenrecord or wake/unlock the device from this route.
            with phone.locked():
                session.check(cookie)
                require(session.tab)
                require_operator_screen()
            self.started = True
            self.respond(200, kind="text/event-stream")
            self.send_event(cookie, b": connected\n\n")
            self.snapshots(cookie, expires)
            return
        with self.capture(cookie, CAPTURE_COMMAND) as proc:
            assert proc.stdout is not None
            self.started = True
            self.respond(200, kind="text/event-stream")
            self.send_event(cookie, b": connected\n\n")
            fd = proc.stdout.fileno()
            buf = bytearray()
            latest = bytearray()
            next_frame = 0.0
            heartbeat = time.monotonic() + 2
            first = time.monotonic() + FIRST_FRAME_TIMEOUT
            while True:
                # Coalesce bursty updates, but always deliver the last one
                # even if the display immediately stops changing.
                wait = max(0.0, next_frame - time.monotonic()) if latest else 1.0
                ready, _, _ = select.select([fd], [], [], wait)
                now = time.monotonic()
                # A long package transaction can block a heartbeat until
                # after Android has exited. Drain queued bytes and check its
                # exit code before declaring the capture stalled.
                if not ready and now > expires + 6:
                    return
                if now >= heartbeat:
                    self.send_event(cookie, b": live\n\n")
                    heartbeat = now + 2
                eof = False
                if ready:
                    chunk = os.read(fd, min(65536, FRAME + len(HEADER) - len(buf)))
                    eof = not chunk
                    buf.extend(chunk)
                    if len(buf) == FRAME + len(HEADER):
                        require(buf.startswith(HEADER))
                        latest, buf = buf, bytearray()
                if latest and (now >= next_frame or eof):
                    packet = base64.b64encode(
                        zlib.compress(memoryview(latest)[len(HEADER) :], 1)
                    )
                    self.send_event(cookie, b"data:" + packet + b"\n\n", until=expires)
                    latest.clear()
                    # Preserve fast UI motion without sending photo-sized
                    # frames faster than the tunnel can usefully deliver.
                    next_frame = now + max(
                        FRAME_INTERVAL, len(packet) / STREAM_BYTES_PER_SECOND
                    )
                if eof:
                    # A dropped or truncated capture must never be treated
                    # as a normal rotation by an in-progress APK request.
                    if (
                        next_frame
                        and not buf
                        and now >= expires
                        and proc.wait(timeout=3) == CAPTURE_EXPIRED
                    ):
                        self.send_event(cookie, b": capture-expired\n\n")
                    return
                # The heartbeat can wait on an operator action. Drain a
                # newly readable frame or EOF before switching producers.
                if (
                    not next_frame
                    and not buf
                    and now >= first
                    and proc.poll() is None
                    and not select.select([fd], [], [], 0)[0]
                ):
                    break
        self.snapshots(cookie, expires)


class Server(ThreadingHTTPServer):
    # Load cert-manager renewals per connection. Never block the accept loop
    # on an incomplete handshake or dump an exception containing request data.
    def finish_request(self, request: Any, client_address: Any) -> None:
        request.settimeout(8)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_cert_chain(TLS / "tls.crt", TLS / "tls.key")
        try:
            with context.wrap_socket(request, server_side=True) as conn:
                super().finish_request(conn, client_address)
        except (ssl.SSLError, ConnectionError, TimeoutError):
            return  # Includes TCP readiness probes without a TLS handshake.

    def handle_error(self, request: Any, client_address: Any) -> None:
        print("Operator request failed.", file=sys.stderr)


def expire_idle() -> None:
    while True:
        time.sleep(3)
        with phone.locked():
            session.expire()


if __name__ == "__main__":
    phone.yuu_apk.clean_staging()
    with phone.locked():
        if (phone.WEB / "active").exists():
            session.finish()
    threading.Thread(target=expire_idle, daemon=True).start()
    with Server(("0.0.0.0", 8444), Viewer) as server:
        server.serve_forever()
