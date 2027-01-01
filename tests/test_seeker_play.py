"""Offline frame-to-input tests. All phone, window, package and image data are synthetic."""

import base64
import hashlib
import io
import struct
import subprocess
import time
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "workloads/android"
GAME = "example.game"
POLICY = b"    showing=false\n    inputRestricted=false\n"
MAIN = b"Window{beef u0 example.game/.Main}"
UI = ("-tt", "uiautomator", "dump", "/dev/tty")
WINDOWS = ("dumpsys", "window", "windows")
FOCUS = ("dumpsys", "window", "displays")
SYS = "com.android.systemui"


def activity():
    return ["game-activity", GAME, time.time_ns() // 1_000_000 + 30_000]


def png(width=600, height=1335):
    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\x01\x10\x20\xff" * width) * height))
        + chunk(b"IEND", b"")
    )


def layer(
    n,
    name=MAIN,
    package=GAME,
    uid=10600,
    kind="BASE_APPLICATION",
    bounds="[0,0][1200,2670]",
    flags="LAYOUT_IN_SCREEN FULLSCREEN",
):
    return (
        f"  Window #{n} {name.decode()}:\n"
        f"    mDisplayId=0 taskId=41 mSession=Session{{...}}\n"
        f"    mOwnerUid={uid} showForAllUsers=false package={package} appop=NONE\n"
        f"    mAttrs={{(0,0)(fillxfill) ty={kind} fmt=RGBX_8888\n"
        f"      fl={flags}\n"
        "      pfl=TRUSTED_OVERLAY IS_ROUNDED_CORNERS_OVERLAY}\n"
        "    mActivityRecord=ActivityRecord{abc u0 example.game/example.game.Main t41}\n"
        "    mViewVisibility=0x0 mHaveFrame=true mObscured=false\n"
        "    mHasSurface=true isReadyForDisplay()=true\n"
        f"    Frames: parent={bounds} display={bounds} frame={bounds} last={bounds}\n"
        "    isOnScreen=true\n    isVisible=true\n"
    ).encode()


def tree(rotation=0):
    return (
        f'<hierarchy rotation="{rotation}"><node package="{GAME}" password="false" '
        'class="android.view.SurfaceView" text="Play" /></hierarchy>'
    ).encode()


class USB:
    """Fake transport that insists on the exact pinned protocol."""

    def __init__(self):
        self.replies = {
            ("getprop", "ro.product.model"): b"Seeker\n",
            ("getprop", "ro.build.version.release"): b"16\n",
            ("getprop", "sys.boot_completed"): b"1\n",
            ("wm", "size"): b"Physical size: 1200x2670\n",
            ("dumpsys", "power"): b" mWakefulness=Awake\n",
            ("dumpsys", "window", "policy"): POLICY,
            FOCUS: b"  init=1200x2670 cur=1200x2670 app=1200x2670\n mCurrentFocus="
            + MAIN
            + b"\n",
            WINDOWS: layer(0),
            UI: tree(),
        }
        self.calls = []
        self.packets = []
        self.released = []
        self.first = b"0"
        self.data = png()
        self.controls = hashlib.sha256(tree()).digest()
        self.last_check = lambda: None
        self.before = lambda: None
        self.after = lambda: None
        self.result = 0

    def adb(self, *args, **kw):
        assert args[0] == "shell" and args[1:] in self.replies
        self.calls.append(args[1:])
        return self.replies[args[1:]]

    def process(self, argv, **kwargs):
        assert argv[1:8] == ["-H", "127.0.0.1", "-P", "5037", "-d", "shell", "-T"]
        assert len(argv) == 9
        dex = (ROOT / "SeekerPlay.dex").read_bytes()
        assert hashlib.sha256(dex).hexdigest() in argv[-1]
        assert "homelab.android.SeekerPlay" in argv[-1]
        assert GAME not in argv[-1] and "screencap" not in argv[-1]
        assert kwargs["stderr"] == subprocess.DEVNULL and kwargs["bufsize"] == 0
        self.before()
        transport = self

        class Process:
            stdin = io.BytesIO()
            stdout = io.BytesIO(transport.first)
            returncode = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                assert self.returncode is not None

            def communicate(self, input, timeout):
                assert 0 < timeout <= 5
                data = self.stdin.getvalue()
                assert data[: len(dex)] == dex
                wire = data[len(dex) :]
                values = struct.unpack_from(">B9i", wire)
                if values[0] == 4:
                    assert len(input) == 9 and input[:1] == b"\1"
                    assert (
                        struct.unpack_from(">q", input, 1)[0]
                        > time.time_ns() // 1_000_000
                    )
                elif values[0] in (2, 3):
                    assert len(input) == 33 and input[:1] == b"\1"
                    transport.last_check()
                    if input[1:] != transport.controls:
                        self.returncode = 0
                        return b"", None
                else:
                    assert input == b"\1"
                assert values[1:3] == (10600, 41)
                assert wire[37:] == b"\0\x0cexample.game\0\x11example.game.Main"
                transport.packets.append(values)
                transport.released.append(values[0])
                self.returncode = transport.result
                transport.after()
                return (
                    transport.controls + transport.data if values[0] == 1 else b"K",
                    None,
                )

            def poll(self):
                return self.returncode

            def wait(self, timeout):
                assert self.stdin.closed
                self.returncode = 0

        return Process()


@pytest.fixture
def device(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import control
    import seeker_play

    usb = USB()
    for name in ("STATE", "WEB"):
        path = tmp_path / name
        path.mkdir()
        monkeypatch.setattr(control, name, path)
    monkeypatch.setattr(control, "PHYSICAL", True)
    monkeypatch.setattr(control, "adb", usb.adb)
    monkeypatch.setattr(seeker_play.subprocess, "Popen", usb.process)
    monkeypatch.setattr(seeker_play.select, "select", lambda *a: ([1], [], []))
    seeker_play.forget()
    yield control, seeker_play, usb
    seeker_play.forget()
    assert control._display_deadline.get() is None


def capture(control):
    return control.dispatch(["game-screen", GAME])


def test_lookup_installed_game_only_returns_metadata(device):
    c, g, u = device
    assert c.dispatch(["game-status"]) == {
        "state": "ready",
        "package": GAME,
        "width": 600,
        "height": 1335,
    }
    assert u.released == [0] and UI not in u.calls and g._frame is None
    assert not any("pm" in call for call in u.calls)


@pytest.mark.parametrize("landscape", [False, True])
def test_one_snapshot_one_gesture(device, landscape):
    c, g, u = device
    width, height = 600, 1335
    if landscape:
        width, height = height, width
        u.first = b"1"
        u.data = png(width, height)
        u.replies[FOCUS] = u.replies[FOCUS].replace(b"cur=1200x2670", b"cur=2670x1200")
        u.replies[WINDOWS] = layer(0, bounds="[0,0][2670,1200]")
        u.replies[UI] = tree(1)
    reply = capture(c)
    assert (
        reply["package"] == GAME
        and reply["width"] == width
        and reply["height"] == height
    )
    assert base64.b64decode(reply["png"]) == u.data
    assert len(reply["frame"]) == 24 and u.calls.count(UI) == 2
    assert u.packets == [(1, 10600, 41, width * 2, height * 2, 0, 0, 0, 0, 0)]
    assert c.dispatch(activity()) == {"ok": True}
    tap = ["game-tap", reply["frame"], 123, 456]
    assert c.dispatch(tap) == {"ok": True}
    assert u.packets[-1][5:] == (247, 913, 247, 913, 0)
    with pytest.raises(c.Refused):
        c.dispatch(tap)
    reply = capture(c)
    assert c.dispatch(["game-swipe", reply["frame"], 50, 90, 110, 280, 300]) == {
        "ok": True
    }
    assert u.packets[-1][5:] == (101, 181, 221, 561, 300)
    assert u.released == [1, 4, 2, 1, 3] and g._frame is None


@pytest.mark.parametrize(
    "state,key,value",
    [
        ("asleep", ("dumpsys", "power"), b" mWakefulness=Asleep\n"),
        ("locked", ("dumpsys", "window", "policy"), POLICY.replace(b"false", b"true")),
        ("unavailable", ("dumpsys", "window", "policy"), POLICY + POLICY),
        ("unsupported", ("getprop", "ro.build.version.release"), b"15"),
        ("unavailable", ("getprop", "sys.boot_completed"), b"0"),
        ("obstructed", FOCUS, b"cur=1200x2670\n mCurrentFocus=null\n"),
        (
            "obstructed",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u10 example.game/.Main}\n",
        ),
        (
            "not_game",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u0 com.android.vending/.Main}\n",
        ),
        (
            "not_game",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u0 com.yuurewards.app/.Main}\n",
        ),
        (
            "sensitive",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u0 example.game/.LoginActivity}\n",
        ),
    ],
)
def test_state_denials_are_bounded(device, state, key, value):
    c, g, u = device
    u.replies[key] = value
    assert c.dispatch(["game-status"]) == {"state": state}
    for cmd in (["game-screen", GAME], activity()):
        with pytest.raises(c.Refused):
            c.dispatch(cmd)
    assert not u.released and UI not in u.calls and g._frame is None
    if state in ("locked", "asleep"):
        assert FOCUS not in u.calls


@pytest.mark.parametrize(
    "old,new",
    [
        (b"mObscured=false", b"mObscured=true"),
        (b"mObscured=false", b"mObscured=false mObscured=true"),
        (b"mHaveFrame=true", b"mHaveFrame=false"),
        (b"Window #0", b"Window #1"),
        (b"mOwnerUid=10600", b"mOwnerUid=1000"),
        (b"mOwnerUid=10600", b"mOwnerUid=110600"),
        (b"package=example.game", b"package=example.other"),
        (b"mDisplayId=0", b"mDisplayId=1"),
        (b"taskId=41", b"taskId=45"),
        (b"example.game.Main t41", b"example.game.Menu t41"),
        (b"mHasSurface=true", b"mHasSurface=false"),
        (b"isVisible=true", b"isVisible=false"),
        (b"BASE_APPLICATION", b"APPLICATION_OVERLAY"),
        (b"LAYOUT_IN_SCREEN", b"NOT_FOCUSABLE"),
        (b"LAYOUT_IN_SCREEN", b"NOT_TOUCHABLE"),
        (b"LAYOUT_IN_SCREEN", b"SECURE"),
        (b"frame=[0,0]", b"frame=[1,1]"),
    ],
)
def test_untrusted_windows_disclose_nothing(device, old, new):
    c, _g, u = device
    u.replies[WINDOWS] = layer(0).replace(old, new)
    state = c.dispatch(["game-status"])
    assert state == {"state": "sensitive" if new == b"SECURE" else "obstructed"}
    with pytest.raises(c.Refused):
        capture(c)
    assert UI not in u.calls and not u.released


@pytest.mark.parametrize(
    "kind",
    [
        "NOTIFICATION_SHADE",
        "INPUT_METHOD",
        "APPLICATION_OVERLAY",
        "APPLICATION",
        "ACCESSIBILITY_OVERLAY",
    ],
)
@pytest.mark.parametrize("behind", [True, False])
def test_unknown_layers_never_allowed(device, kind, behind):
    c, _g, u = device
    extra = layer(int(behind), b"Window{bab u0 Others}", SYS, 1010, kind)
    u.replies[WINDOWS] = layer(0) + extra if behind else extra + layer(1)
    assert c.dispatch(["game-status"]) == {"state": "obstructed"}
    assert not u.released and UI not in u.calls


def test_system_bars_and_inert_decoration_are_not_targets(device):
    c, _g, u = device
    u.replies[WINDOWS] = (
        layer(
            0, b"Window{aaa u0 StatusBar}", SYS, 1010, "STATUS_BAR", "[0,0][1200,112]"
        )
        + layer(
            1,
            b"Window{bbb u0 NavigationBar0}",
            SYS,
            1010,
            "NAVIGATION_BAR",
            "[0,2480][1200,2670]",
        )
        + layer(
            2,
            b"Window{ccc u0 ScreenDecorHwcOverlay}",
            SYS,
            1010,
            "NAVIGATION_BAR_PANEL",
            flags="NOT_FOCUSABLE NOT_TOUCHABLE",
        )
        + layer(3)
    )
    for pos in [(54, 55), (345, 1240)]:
        ref = capture(c)["frame"]
        with pytest.raises(c.Refused):
            c.dispatch(["game-tap", ref, *pos])
    ref = capture(c)["frame"]
    assert c.dispatch(["game-tap", ref, 123, 456]) == {"ok": True}
    assert u.released == [1, 1, 1, 2]


@pytest.mark.parametrize(
    "invalid",
    [
        b"password",
        b"WEBVIEW",
        b"Google Login",
        b"Purchase",
        b"Checkout",
        b"Wallet",
        b"PayPal",
        b"android.widget.EditText",
        b"example@invalid.test",
        b"Sign in",
        "付款".encode(),
        "驗證碼".encode(),
        "授权".encode(),
        b"x" * 2049,
    ],
)
@pytest.mark.parametrize("when", ["before", "after"])
def test_sensitive_ui_never_returns_pixels(device, invalid, when):
    c, g, u = device

    def change():
        u.replies[UI] = tree().replace(b"Play", invalid)

    if when == "before":
        change()
    else:
        u.after = change
    with pytest.raises(c.Refused) as exc:
        capture(c)
    assert invalid not in str(exc.value).encode()
    assert g._frame is None
    assert u.released == ([] if when == "before" else [1])


@pytest.mark.parametrize(
    "value",
    [
        b"",
        b"<hierarchy/>",
        b"<!DOCTYPE test>" + tree(),
        tree(1),
        tree().replace(b'password="false"', b'password="true"'),
        tree().replace(b'password="false"', b'editable="true" password="false"'),
        tree().replace(b"example.game", b"other.app"),
    ],
)
def test_unverified_hierarchy_blocks_both_paths(device, value):
    c, g, u = device
    ref = capture(c)["frame"]
    u.replies[UI] = value
    for cmd in (
        ["game-tap", ref, 100, 100],
        ["game-screen", GAME],
        activity(),
    ):
        with pytest.raises(c.Refused):
            c.dispatch(cmd)
    assert u.released == [1] and g._frame is None


@pytest.mark.parametrize(
    "bad",
    [
        ["game-status", "extra"],
        ["game-screen"],
        ["game-screen", "wrong.game"],
        ["game-screen", "example.game; exit 0"],
        ["game-screen", None],
        ["game-activity", GAME, 1],
        ["game-activity", GAME],
        ["game-activity", GAME, True],
        ["game-activity", GAME, None],
        ["game-activity", GAME, "1000000"],
        ["game-launch", GAME],
        ["game-tap", "bad", 2, 3],
        ["game-swipe", {}, 1, 2, 3, 4, 350],
        ["screen"],
        ["game-back"],
        ["game-type", "text"],
    ],
)
def test_unsupported_inputs_do_not_dispatch(device, bad):
    c, _g, u = device
    with pytest.raises(c.Refused):
        c.dispatch(bad)
    assert not u.released and UI not in u.calls


@pytest.mark.parametrize("delay", [-1, 0, 600001])
def test_hold_deadline_checked_before_any_device_access(device, monkeypatch, delay):
    c, g, u = device
    monkeypatch.setattr(g.time, "time_ns", lambda: 1000_000_000)
    with pytest.raises(c.Refused):
        c.dispatch(["game-activity", GAME, 1000 + delay])
    assert not u.calls and not u.released


def test_hold_deadline_checked_again_before_release(device, monkeypatch):
    c, g, u = device
    monkeypatch.setattr(g.time, "time_ns", lambda: 1000_000_000)
    u.before = lambda: monkeypatch.setattr(g.time, "time_ns", lambda: 2000_000_000)
    with pytest.raises(c.Refused):
        c.dispatch(["game-activity", GAME, 2000])
    assert UI in u.calls and not u.released


@pytest.mark.parametrize("when", ["during_capture", "before_tap", "before_swipe"])
@pytest.mark.parametrize(
    "changed", [b'text="Exit"', b'bounds="[2,2][30,50]"', b'enabled="false"']
)
def test_changed_menu_same_window_and_activity(device, when, changed):
    c, g, u = device

    def replace():
        u.replies[UI] = tree().replace(b'text="Play"', changed)

    if when == "during_capture":
        u.after = replace
        with pytest.raises(c.Refused):
            capture(c)
    else:
        ref = capture(c)["frame"]
        replace()
        with pytest.raises(c.Refused):
            c.dispatch(
                ["game-tap", ref, 100, 100]
                if when == "before_tap"
                else ["game-swipe", ref, 101, 144, 300, 240, 230]
            )
    assert g._frame is None and u.released == [1]


@pytest.mark.parametrize(
    "gesture",
    [
        [100],
        [100, 100, 0],
        [True, 100],
        [100, -1],
        [0, 1],
        [599, 1334],
        [600, 60],
        [123, 1.2],
        [120, 100, 120, 100, 100],
        [120, 100, 121, 100, True],
        [120, 100, 180, 180, 79],
        [120, 100, 180, 180, 1001],
        [120, 100, 700, 400, 300],
    ],
)
def test_out_of_bounds_gestures_are_consumed(device, gesture):
    c, g, u = device
    ref = capture(c)["frame"]
    with pytest.raises(c.Refused):
        c.dispatch(["game-swipe" if len(gesture) > 3 else "game-tap", ref, *gesture])
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [1] and g._frame is None


@pytest.mark.parametrize(
    "change",
    [
        "uid",
        "task",
        "record",
        "window",
        "app",
        "rotation",
        "private",
        "renewed",
        "timeout",
        "late",
        "hidden",
    ],
)
def test_stale_frames_never_tap(device, monkeypatch, change):
    c, g, u = device
    ref = capture(c)["frame"]

    def replaced(old, new):
        for key in (FOCUS, WINDOWS):
            u.replies[key] = u.replies[key].replace(old, new)

    if change == "uid":
        replaced(b"10600", b"10601")
    elif change == "task":
        replaced(b"taskId=41", b"taskId=46")
        replaced(b" t41}", b" t46}")
    elif change == "record":
        replaced(b"Record{abc", b"Record{d00d")
    elif change == "window":
        replaced(b"{beef", b"{dead")
    elif change == "app":
        replaced(b"example.game", b"other.game")
    elif change == "rotation":
        u.first = b"2"
    elif change == "private":
        (c.STATE / "private").touch()
    elif change == "renewed":
        capture(c)
    elif change == "timeout":
        monkeypatch.setattr(
            g.time, "monotonic", lambda: g._frame.until if g._frame else 1e15
        )
    elif change == "late":
        u.before = lambda: replaced(b"{beef", b"{dead")
    elif change == "hidden":
        (c.STATE / "private").touch()
        c.dispatch(["status"])
        (c.STATE / "private").unlink()
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert all(v == 1 for v in u.released) and g._frame is None


@pytest.mark.parametrize("change", ["lock", "record", "protected", "switched"])
def test_capture_invalidated_by_late_focus_changes(device, change):
    c, g, u = device

    def after():
        if change == "lock":
            u.replies[("dumpsys", "window", "policy")] = POLICY.replace(
                b"false", b"true"
            )
        elif change == "record":
            u.replies[WINDOWS] = layer(0).replace(b"Record{abc", b"Record{eee")
        elif change == "protected":
            u.replies[WINDOWS] = layer(0, flags="SECURE")
        else:
            u.replies[FOCUS] = u.replies[FOCUS].replace(b"{beef", b"{dead")

    u.after = after
    with pytest.raises(c.Refused):
        capture(c)
    assert u.released == [1] and g._frame is None


@pytest.mark.parametrize("signal", [b"N", b"", b"R", b"4", b"1"])
def test_no_release_for_invalid_helper_proofs(device, signal):
    c, _g, u = device
    u.first = signal
    assert c.dispatch(["game-status"])["state"] in (
        "not_game",
        "unavailable",
        "obstructed",
    )
    with pytest.raises(c.Refused):
        capture(c)
    assert UI not in u.calls and not u.released


@pytest.mark.parametrize(
    "data", [b"", b"not an image", png(1335, 600), png() + b"garbage", b"x" * 3500001]
)
def test_response_has_to_be_a_bounded_frame(device, data):
    c, g, u = device
    u.data = data
    with pytest.raises(c.Refused):
        capture(c)
    assert g._frame is None


def test_rejected_display_reply_never_replays(device):
    c, _g, u = device
    ref = capture(c)["frame"]
    u.result = 1
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [1, 2]


def test_corrupt_helper_unavailable(device, monkeypatch):
    c, g, u = device
    monkeypatch.setattr(g, "DIGEST", "wrong")
    assert c.dispatch(["game-status"]) == {"state": "unavailable"}
    assert not u.released


def test_no_new_game_path_on_emulator_or_during_private_use(device, monkeypatch):
    c, _g, u = device
    (c.WEB / "active").touch()
    with pytest.raises(c.Refused):
        c.dispatch(["game-status"])
    assert not u.calls
    (c.WEB / "active").unlink()
    monkeypatch.setattr(c, "PHYSICAL", False)
    with pytest.raises(c.Refused):
        c.dispatch(["game-screen", GAME])
    assert UI not in u.calls and not u.released


def test_frame_survives_read_only_status_but_not_private_transition(device):
    c, g, u = device
    ref = capture(c)["frame"]
    assert c.dispatch(["game-status"])["state"] == "ready"
    assert c.dispatch(["game-tap", ref, 100, 100]) == {"ok": True}
    ref = capture(c)["frame"]
    before = c.STATE.stat().st_mtime_ns
    import os

    os.utime(c.STATE, ns=(before, before + 1000000))
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [1, 0, 2, 1] and g._frame is None


def test_frame_consumed_on_failed_device_check(device):
    c, g, u = device
    ref = capture(c)["frame"]
    u.replies["getprop", "ro.product.model"] = b"another\n"
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    u.replies["getprop", "ro.product.model"] = b"Seeker\n"
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [1] and g._frame is None


@pytest.mark.parametrize("swipe", [False, True])
def test_handset_rejects_late_control_change_after_last_controller_check(device, swipe):
    c, g, u = device
    shot = capture(c)
    assert set(shot) == {"package", "width", "height", "frame", "png"}
    u.last_check = lambda: setattr(u, "controls", hashlib.sha256(b"Exit").digest())
    with pytest.raises(c.Refused):
        c.dispatch(
            ["game-swipe", shot["frame"], 120, 155, 450, 480, 320]
            if swipe
            else ["game-tap", shot["frame"], 120, 155]
        )
    assert u.released == [1] and g._frame is None


@pytest.mark.parametrize("signature", [b"", b"x" * 31, b"x" * 33])
def test_incomplete_or_extra_handset_proof_cannot_authorize_a_gesture(
    device, signature
):
    c, g, u = device
    u.controls = signature
    with pytest.raises(c.Refused):
        capture(c)
    assert g._frame is None


def test_cli_to_control_and_back(device, tmp_path, monkeypatch, capsys):
    import json

    pytest.importorskip("mcp")
    import android_cli
    import android_mcp

    c, _g, u = device

    def send(*args):
        try:
            request = json.loads(json.dumps(args))
            return json.loads(json.dumps(c.dispatch(request)))
        except c.Refused as error:
            raise android_mcp.ToolError(str(error)) from None

    monkeypatch.setattr(android_mcp, "command", send)

    def cli(*args, code=0):
        assert android_cli.main(["--json", "game", *args]) == code
        out, err = capsys.readouterr()
        assert not err and "iVBOR" not in out
        return json.loads(out)

    path = tmp_path / "view.png"
    response = cli("screenshot", "--output", str(path))
    assert path.read_bytes() == u.data and response["width"] == 600
    ref = response["frame"]
    assert cli("tap", "--frame", ref, "400", "251") == {"ok": True}
    assert u.packets[-1][5:] == (801, 503, 801, 503, 0)
    assert cli("tap", "--frame", ref, "400", "251", code=1)["ok"] is False
    response = cli("screenshot", "--output", str(tmp_path / "second.png"))
    assert response["frame"] != ref
    assert cli("swipe", "--frame", response["frame"], "230", "212", "311", "712") == {
        "ok": True
    }
    assert u.packets[-1][5:] == (461, 425, 623, 1425, 350)
    assert u.released == [0, 1, 2, 0, 1, 3]
