"""Offline frame-to-input tests. All phone, window, package and image data are synthetic."""

import base64
import hashlib
import io
import struct
import subprocess
import time
import zlib
from pathlib import Path
from unittest.mock import Mock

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
        }
        self.calls = []
        self.packets = []
        self.released = []
        self.first = b"0"
        self.data = png()
        self.expiry = struct.pack(">q", 101000)
        self.controls = hashlib.sha256(b"Play").digest()
        self.denied = None
        self.capture_error = None
        self.preflight_reply = b"C"
        self.return_reply = b"R"
        self.last_check = lambda: None
        self.before = lambda: None
        self.after = lambda: None
        self.result = 0
        self.activity = "example.game.Main"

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
                elif values[0] in (2, 3, 6, 7):
                    assert len(input) == 41 and input[:1] == b"\1"
                    transport.last_check()
                    if (
                        input[1:9] != transport.expiry
                        or input[9:] != transport.controls
                    ):
                        self.returncode = 0
                        return b"", None
                else:
                    assert input == b"\1"
                assert values[1:3] == (10600, 41)
                expected_wire = (
                    struct.pack(">H", len(GAME))
                    + GAME.encode()
                    + struct.pack(">H", len(transport.activity))
                    + transport.activity.encode()
                )
                assert wire[37:] == expected_wire
                transport.packets.append(values)
                transport.released.append(values[0])
                self.returncode = transport.result
                transport.after()
                if values[0] == 1 and transport.capture_error is not None:
                    return transport.capture_error, None
                if transport.denied == values[0]:
                    return b"", None
                if values[0] == 5:
                    return transport.preflight_reply, None
                if values[0] == 7:
                    return transport.return_reply, None
                return (
                    transport.expiry + transport.controls + transport.data
                    if values[0] == 1
                    else b"K",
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
    assert UI not in usb.calls  # No UI hierarchy or rotation-changing dump utility.


def capture(control):
    return control.dispatch(["game-screen", GAME])


def test_preflight_has_no_frame_no_touch_and_no_activity(device):
    c, g, u = device
    ref = capture(c)["frame"]
    u.packets.clear()
    u.released.clear()
    assert c.dispatch(["game-preflight", GAME]) == {"check": "controls_clear"}
    assert u.packets == [(5, 10600, 41, 1200, 2670, 0, 0, 0, 0, 0)]
    assert g._frame is None
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [5]


@pytest.mark.parametrize(
    "marker,code",
    [
        (b"!input_changed", "input_changed"),
        (b"!observer_busy", "observer_busy"),
        (b"!observer_initial", "observer_initial"),
        (b"!observer_changed", "observer_changed"),
        (b"!window_changed", "window_changed"),
        (b"!controls_changed", "controls_changed"),
    ],
)
def test_explain_preflight_keeps_changes_blocked(device, marker, code):
    c, g, u = device
    u.preflight_reply = marker
    assert c.dispatch(["game-preflight", GAME]) == {"check": "changing"}
    u.preflight_reply = b"C"
    ref = capture(c)["frame"]
    u.preflight_reply = marker
    u.released.clear()
    assert c.dispatch(["game-preflight", GAME, "explain"]) == {"check": code}
    assert g._frame is None
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [5]


@pytest.mark.parametrize(
    "marker,code",
    [
        (b"C", "controls_clear"),
        (b"!controls_policy", "controls_policy"),
        (b"!controls_owner", "obstructed"),
        (b"!observer_busy\n", "unavailable"),
        (b"!observer_initial sensitive", "unavailable"),
        (b"!snapshot_policy", "unavailable"),
        (b"!identity_changed", "unavailable"),
        (b"!controls_clear", "unavailable"),
    ],
)
def test_explain_preflight_cannot_promote_markers(device, marker, code):
    c, g, u = device
    u.preflight_reply = marker
    assert c.dispatch(["game-preflight", GAME, "explain"]) == {"check": code}
    assert g._frame is None and u.released == [5]


def test_explain_preflight_keeps_early_and_late_guards(device):
    c, g, u = device
    request = ["game-preflight", GAME, "explain"]
    assert c.dispatch(["game-preflight", "other.game", "explain"]) == {
        "check": "obstructed"
    }
    for arg in [42, True, "verbose", [], {}]:
        with pytest.raises(c.Refused):
            c.dispatch(["game-preflight", GAME, arg])
    u.first = b"!observer_busy"
    assert c.dispatch(request) == {"check": "unavailable"}
    u.first = b"!input_changed"
    assert c.dispatch(request) == {"check": "input_changed"}
    assert not u.released
    u.first = b"0"
    u.after = lambda: u.replies.update({WINDOWS: layer(0).replace(b"10600", b"10601")})
    assert c.dispatch(request) == {"check": "identity_changed"}
    (c.STATE / "private").touch()
    with pytest.raises(c.Refused, match="Private mode"):
        c.dispatch(request)
    assert u.released == [5] and g._frame is None


@pytest.mark.parametrize(
    "reply,check",
    [
        (b"!controls_policy", "controls_policy"),
        (b"!controls_limit", "controls_limit"),
        (b"!controls_embedded", "controls_embedded"),
        (b"!task_isolation", "task_isolation"),
        (b"!observer_changed", "changing"),
        (b"!input_changed", "changing"),
        (b"!window_changed", "changing"),
        (b"!controls_changed", "changing"),
        (b"!controls_owner", "obstructed"),
        (b"!controls_root", "unavailable"),
        (b"!controls_child", "unavailable"),
        (b"!controls_clear", "unavailable"),
        (b"!controls_embedded\\n", "unavailable"),
        (b"!private.example", "unavailable"),
        (b"!snapshot_policy", "unavailable"),
        (b"", "unavailable"),
        (b"K", "unavailable"),
        (b"C!", "unavailable"),
        (png(), "unavailable"),
    ],
)
def test_preflight_denial_is_fixed_and_never_grants_an_action(device, reply, check):
    c, g, u = device
    u.preflight_reply = reply
    assert c.dispatch(["game-preflight", GAME]) == {"check": check}
    assert u.released == [5] and g._frame is None


@pytest.mark.parametrize(
    "early,check",
    [
        (b"!task_isolation", "task_isolation"),
        (b"!input_changed", "changing"),
        (b"!input_changed!", "unavailable"),
        (b"!controls_embedded", "unavailable"),
        (b"!observer_changed", "unavailable"),
        (b"!controls_clear", "unavailable"),
    ],
)
def test_preflight_early_failure_never_releases_the_observer(device, early, check):
    c, g, u = device
    u.first = early
    assert c.dispatch(["game-preflight", GAME]) == {"check": check}
    assert not u.released and g._frame is None


def test_preflight_failure_modes(device):
    c, g, u = device
    u.result = 1
    assert c.dispatch(["game-preflight", GAME]) == {"check": "unavailable"}
    u.result = 0
    u.after = lambda: u.replies.update({WINDOWS: layer(0).replace(b"10600", b"10601")})
    assert c.dispatch(["game-preflight", GAME]) == {"check": "changing"}
    assert u.released == [5, 5] and g._frame is None


def test_preflight_is_game_bound_and_respects_private_mode(device):
    c, g, u = device
    assert c.dispatch(["game-preflight", "other.game"]) == {"check": "obstructed"}
    with pytest.raises(c.Refused):
        c.dispatch(["game-preflight", GAME, 42])
    with pytest.raises(c.Refused):
        c.dispatch(["game-preflight"])
    (c.STATE / "private").touch()
    with pytest.raises(c.Refused, match="Private mode"):
        c.dispatch(["game-preflight", GAME])
    assert not u.released and g._frame is None


@pytest.mark.parametrize("early", [True, False])
def test_capture_stage_is_reported_without_releasing_an_early_refusal(device, early):
    c, g, u = device
    capture(c)
    if early:
        u.first = b"!input_timeout"
    else:
        u.capture_error = b"!controls_policy"
    with pytest.raises(c.Refused) as exc:
        capture(c)
    reason = "input_timeout" if early else "controls_policy"
    assert str(exc.value) == "Game capture failed. " + reason
    assert u.released == ([1] if early else [1, 1])
    assert g._frame is None


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize(
    "output",
    [
        b"!",
        b"!controls_policy\n",
        b"!wrong.package",
        b"!\xff",
        b"!ready",
        b"!" + b"x" * 100,
    ],
)
def test_capture_diagnostics_discard_unexpected_output(device, output, early):
    c, g, u = device
    if early:
        u.first = output
    else:
        u.capture_error = output
    with pytest.raises(c.Refused) as exc:
        capture(c)
    assert (
        str(exc.value)
        == "Game operation unavailable. Check the game and request a new frame."
    )
    assert g._frame is None
    assert u.released == ([] if early else [1])


def test_diagnostics_only_run_status_and_discard_previous_frame(device):
    c, g, u = device
    ref = capture(c)["frame"]
    u.packets.clear()
    u.released.clear()
    assert c.dispatch(["game-diagnose"]) == {"check": "ready"}
    assert [p[0] for p in u.packets] == [0] and u.released == [0]
    assert g._frame is None
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [0]


@pytest.mark.parametrize(
    "old,new,check",
    [
        (b"mHasSurface=true", b"mHasSurface=false", "window_surface"),
        (b"isVisible=true", b"isVisible=false", "window_transition"),
        (b"mDisplayId=0", b"mDisplayId=1", "window_display"),
        (b"mOwnerUid=10600", b"mOwnerUid=999", "app_owner"),
        (b"frame=[0,0]", b"frame=[0,100]", "app_edge"),
        (b"frame=[0,0]", b"frame=[0,900]", "app_bounds"),
        (b"BASE_APPLICATION", b"APPLICATION", "app_secondary"),
        (b"BASE_APPLICATION", b"APPLICATION_OVERLAY", "app_type"),
        (b"mObscured=false", b"mObscured=true", "app_obscured"),
        (b"mHaveFrame=true", b"mHaveFrame=false", "app_visibility"),
        (b"FULLSCREEN", b"SECURE", "sensitive"),
        (b"FULLSCREEN", b"SHOW_WALLPAPER", "sensitive"),
        (b"FULLSCREEN", b"NOT_TOUCHABLE", "app_input"),
        (b"FULLSCREEN", b"SHOW_WHEN_LOCKED", "app_lock_flag"),
        (b"taskId=41", b"taskId=45", "activity_task"),
        (b"example.game.Main t41", b"example.game.Private t41", "activity_identity"),
        (b"example.game.Main t41", b"bad label t41", "activity_format"),
    ],
)
def test_diagnose_refusals_do_not_return_details_or_contact_helper(
    device, old, new, check
):
    c, g, u = device
    u.replies[WINDOWS] = layer(0).replace(old, new)
    assert c.dispatch(["game-diagnose"]) == {"check": check}
    assert check in g.CHECKS
    assert not u.packets and not u.released


def test_diagnostics_enforce_private_mode_and_no_arguments(device):
    c, _g, u = device
    with pytest.raises(c.Refused):
        c.dispatch(["game-diagnose", "game-screen"])
    (c.STATE / "private").touch()
    with pytest.raises(c.Refused, match="Private mode"):
        c.dispatch(["game-diagnose"])
    assert not u.calls and not u.packets


def test_diagnostics_reject_lock_before_focus_and_hide_arbitrary_errors(
    device, monkeypatch
):
    c, g, u = device
    u.replies[("dumpsys", "window", "policy")] = POLICY.replace(b"false", b"true")
    assert c.dispatch(["game-diagnose"]) == {"check": "locked"}
    assert FOCUS not in u.calls and not u.packets
    for exc in (
        c.Refused("private contents"),
        g.Blocked("private"),
        g.Blocked("obstructed", GAME),
    ):
        monkeypatch.setattr(g, "operation", Mock(side_effect=exc))
        assert c.dispatch(["game-diagnose"]) == {"check": "unavailable"}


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
    reply = capture(c)
    assert (
        reply["package"] == GAME
        and reply["width"] == width
        and reply["height"] == height
    )
    assert base64.b64decode(reply["png"]) == u.data
    assert len(reply["frame"]) == 24 and UI not in u.calls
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
        (
            "sensitive",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u0 example.game/.BrowserActivity}\n",
        ),
        (
            "sensitive",
            FOCUS,
            b"cur=1200x2670\n mCurrentFocus=Window{beef u0 example.game/.InAppWebViewActivity}\n",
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


def test_same_package_ad_activity_is_ready(device):
    c, _g, u = device
    u.activity = "com.google.android.gms.ads.AdActivity"
    ad_window = b"Window{beef u0 example.game/com.google.android.gms.ads.AdActivity}"
    u.replies[FOCUS] = (
        b"  init=1200x2670 cur=1200x2670 app=1200x2670\n mCurrentFocus="
        + ad_window
        + b"\n"
    )
    u.replies[WINDOWS] = layer(0, name=ad_window).replace(
        b"example.game/example.game.Main",
        b"example.game/com.google.android.gms.ads.AdActivity",
    )
    assert c.dispatch(["game-status"]) == {
        "state": "ready",
        "package": GAME,
        "width": 600,
        "height": 1335,
    }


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
    "kind,reason",
    [
        ("NOTIFICATION_SHADE", "layer_above_notice"),
        ("INPUT_METHOD", "layer_above_input"),
        ("APPLICATION_OVERLAY", "layer_above_overlay"),
        ("APPLICATION", "layer_above_app"),
        ("ACCESSIBILITY_OVERLAY", "layer_above_overlay"),
        ("APPLICATION_SUB_PANEL", "layer_above_child"),
        ("NAVIGATION_BAR_PANEL", "layer_above_system"),
        ("UNRECOGNIZED", "layer_above"),
    ],
)
@pytest.mark.parametrize("behind", [True, False])
def test_unknown_layers_never_allowed(device, kind, reason, behind):
    c, _g, u = device
    extra = layer(int(behind), b"Window{bab u0 Others}", SYS, 1010, kind)
    u.replies[WINDOWS] = layer(0) + extra if behind else extra + layer(1)
    assert c.dispatch(["game-status"]) == {"state": "obstructed"}
    assert c.dispatch(["game-diagnose"]) == {
        "check": "layer_below" if behind else reason
    }
    assert not u.packets and not u.released and UI not in u.calls


@pytest.mark.parametrize(
    "kind,reason",
    [
        ("BASE_APPLICATION", "layer_above_app_no_touch"),
        ("APPLICATION_PANEL", "layer_above_child_no_touch"),
        ("APPLICATION_OVERLAY", "layer_above_overlay_no_touch"),
        ("INPUT_METHOD_DIALOG", "layer_above_input"),
        ("TOAST", "layer_above_notice"),
        ("DISPLAY_OVERLAY", "layer_above_system"),
    ],
)
def test_extra_layer_is_never_permission_to_observe_or_act(device, kind, reason):
    c, _g, u = device
    ref = capture(c)["frame"]
    u.packets.clear()
    u.released.clear()
    u.replies[WINDOWS] = layer(
        0,
        b"Window{abc u0 Private}",
        "example.unverified",
        10456,
        kind,
        flags="NOT_TOUCHABLE NOT_FOCUSABLE",
    ) + layer(1)
    # First try an unspent frame immediately after the obstruction appears.
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert c.dispatch(["game-diagnose"]) == {"check": reason}
    assert c.dispatch(["game-status"]) == {"state": "obstructed"}
    assert c.dispatch(["game-preflight", GAME]) == {"check": "obstructed"}
    with pytest.raises(c.Refused):
        capture(c)
    u.replies[WINDOWS] = layer(0)
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert not u.packets and not u.released and UI not in u.calls


@pytest.mark.parametrize(
    "original,replacement,reason",
    [
        (b"ty=APPLICATION", b"ty=APPLICATION ty=TOAST", "layer_above"),
        (b"ty=APPLICATION", b"ty=APPLICATION.fake", "layer_above"),
        (b"ty=APPLICATION", b"ty=APPLICATION{future}", "layer_above"),
        (b"ty=APPLICATION", b"ty=APPLICATIONsim={adjust=resize}", "layer_above"),
        (b"ty=APPLICATION", b"sim={adjust=resize} ty=APPLICATION", "layer_above_app"),
        (b"ty=APPLICATION", b"sim={adjust=resize ty=APPLICATION}", "layer_above"),
        (b"ty=APPLICATION", b"other=APPLICATION", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=SECURE", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=FLAG_SECURE", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=0x2000", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=NOT_TOUCHABLE 0X80002010", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=0x000000010", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=0x00000010", "layer_above_app_no_touch"),
        (b"fmt=RGBX_8888", b"fmt=RGBX_8888}", "layer_above"),
        (b"fl=FULLSCREEN", b"}\n    other={\n      fl=NOT_TOUCHABLE", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=FULLSCREEN\n      fl=NOT_TOUCHABLE", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=IS_NOT_TOUCHABLE", "layer_above_app"),
        (b"fl=FULLSCREEN", b"fl=NOT_TOUCHABLE.fake", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=NOT_TOUCHABLEparamsForRotation:", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=NOT_TOUCHABLE|SECURE", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=  ", "layer_above"),
        (b"fl=FULLSCREEN", b"fl=0x80 NOT_TOUCHABLE", "layer_above_app_no_touch"),
        (
            b"fl=FULLSCREEN",
            (
                b"fl=FULLSCREEN\n    paramsForRotation:\n"
                b"    mAttrs={ty=TOAST\n      fl=NOT_TOUCHABLE"
            ),
            "layer_above_app",
        ),
    ],
)
def test_layer_diagnostic_uses_only_unambiguous_current_attributes(
    device, original, replacement, reason
):
    c, _g, u = device
    extra = layer(
        0,
        b"Window{abc u0 Secret}",
        "example.other",
        10456,
        "APPLICATION",
        flags="FULLSCREEN",
    )
    u.replies[WINDOWS] = extra.replace(original, replacement) + layer(1)
    assert c.dispatch(["game-diagnose"]) == {"check": reason}
    assert c.dispatch(["game-status"]) == {"state": "obstructed"}
    assert not u.packets and not u.released and UI not in u.calls


@pytest.mark.parametrize(
    "kind", ["APPLICATION", "NAVIGATION_BAR", "NAVIGATION_BAR_PANEL"]
)
def test_diagnostics_recognize_taskbar_type_and_owner_refusals(
    device, monkeypatch, kind
):
    c, _g, u = device
    launcher = Mock(return_value=("example.launcher", "example.launcher.Home"))
    monkeypatch.setattr(c, "home_component", launcher)
    u.replies[WINDOWS] = layer(
        0,
        b"Window{aaa u0 Taskbar}",
        "example.unverified",
        1010,
        kind,
        "[0,2480][1200,2670]",
        flags="NOT_FOCUSABLE",
    ) + layer(1)
    assert c.dispatch(["game-status"]) == {"state": "unavailable"}
    assert c.dispatch(["game-diagnose"]) == {"check": "taskbar"}
    assert launcher.call_count == (0 if kind == "APPLICATION" else 2)
    assert not u.packets and not u.released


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


def inset(
    n=0, title="StatusBar", kind="STATUS_BAR", frame="[0,0][1200,112]", package=SYS
):
    raw = layer(
        n,
        f"Window{{aa{n} u0 {title}}}".encode(),
        package,
        1010,
        kind,
        frame,
        flags="NOT_FOCUSABLE DRAWS_SYSTEM_BAR_BACKGROUNDS",
    )
    return (
        raw.replace(b"isVisible=true", b"isVisible=false")
        .replace(b" taskId=41", b"")
        .replace(
            b"    mActivityRecord=ActivityRecord{abc u0 example.game/example.game.Main t41}\n",
            b"",
        )
    )


def system_uid(usb, package=SYS, uid=1010):
    usb.replies[
        ("cmd", "package", "list", "packages", "--user", "0", "-s", "-U", package)
    ] = f"package:{package} uid:{uid}\n".encode()


def test_immersive_system_bars_are_reserved_and_bound_to_frame(device):
    c, _g, u = device
    system_uid(u)
    bars = inset() + inset(1, "NavigationBar0", "NAVIGATION_BAR", "[0,2480][1200,2670]")
    u.replies[WINDOWS] = bars + layer(2)
    assert c.dispatch(["game-status"])["state"] == "ready"
    assert c.dispatch(activity()) == {"ok": True}
    for pos in [(54, 55), (345, 1240)]:
        ref = capture(c)["frame"]
        with pytest.raises(c.Refused):
            c.dispatch(["game-tap", ref, *pos])
    ref = capture(c)["frame"]
    assert c.dispatch(["game-swipe", ref, 100, 120, 300, 450, 260]) == {"ok": True}
    ref = capture(c)["frame"]
    u.replies[WINDOWS] = bars.replace(b"isVisible=false", b"isVisible=true") + layer(2)
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 123, 456])
    assert u.released == [0, 4, 1, 1, 1, 3, 1]


@pytest.mark.parametrize(
    "bounds,edge", [("[0,0][100,1200]", 30), ("[2570,0][2670,1200]", 1300)]
)
def test_immersive_landscape_navigation_strip(device, bounds, edge):
    c, _g, u = device
    system_uid(u)
    u.replies[FOCUS] = u.replies[FOCUS].replace(b"cur=1200x2670", b"cur=2670x1200")
    u.first = b"1"
    u.data = png(1335, 600)
    u.replies[WINDOWS] = inset(0, "NavigationBar0", "NAVIGATION_BAR", bounds) + layer(
        1, bounds="[0,0][2670,1200]"
    )
    ref = capture(c)["frame"]
    with pytest.raises(c.Refused):
        c.dispatch(["game-swipe", ref, 200, 300, edge, 300, 180])
    assert u.released == [1]


@pytest.mark.parametrize("kind", ["NAVIGATION_BAR", "NAVIGATION_BAR_PANEL"])
@pytest.mark.parametrize("hidden", [True, False])
@pytest.mark.parametrize(
    "bounds,edge,rotation",
    [
        ("[0,0][100,1200]", 30, b"3"),
        ("[2570,0][2670,1200]", 1300, b"1"),
    ],
)
def test_three_button_landscape_taskbar_reserves_the_correct_edge(
    device, monkeypatch, kind, hidden, bounds, edge, rotation
):
    c, _g, u = device
    launcher = "example.launcher"
    monkeypatch.setattr(c, "home_component", lambda: (launcher, launcher + ".Home"))
    system_uid(u, launcher)
    u.replies[FOCUS] = u.replies[FOCUS].replace(b"cur=1200x2670", b"cur=2670x1200")
    u.first = rotation
    u.data = png(1335, 600)
    bar = inset(0, "Taskbar", kind, bounds, launcher)
    if not hidden:
        bar = bar.replace(b"isVisible=false", b"isVisible=true")
    app = layer(1, bounds="[0,0][2670,1200]")
    u.replies[WINDOWS] = bar + app
    ref = capture(c)["frame"]
    with pytest.raises(c.Refused):
        c.dispatch(["game-swipe", ref, edge, 125, 675, 300, 180])
    ref = capture(c)["frame"]
    assert c.dispatch(["game-tap", ref, 675, 300]) == {"ok": True}
    u.replies[WINDOWS] = (
        bar
        + b"    mTouchableInsets=3 mGivenInsetsPending=false\n    touchable region=SkRegion((200,0,290,100))\n"
        + app
    )
    assert c.dispatch(["game-diagnose"]) == {"check": "taskbar"}
    assert u.released == [1, 1, 2]


@pytest.mark.parametrize(
    "bounds",
    [
        "[1,0][100,1200]",
        "[0,0][240,1200]",
        "[0,0][100,1199]",
        "[2570,0][2669,1200]",
        "[2350,0][2670,1200]",
        "[2570,2][2670,1200]",
    ],
)
def test_reject_partial_or_oversized_landscape_launcher_strip(device, bounds):
    c, _g, u = device
    u.replies[FOCUS] = u.replies[FOCUS].replace(b"cur=1200x2670", b"cur=2670x1200")
    u.replies[WINDOWS] = inset(
        0, "Taskbar", "NAVIGATION_BAR", bounds, "example.launcher"
    ) + layer(1, bounds="[0,0][2670,1200]")
    assert c.dispatch(["game-diagnose"]) == {"check": "taskbar"}
    assert not u.packets


@pytest.mark.parametrize("kind", ["NAVIGATION_BAR", "NAVIGATION_BAR_PANEL"])
def test_immersive_launcher_taskbar_requires_system_home_and_region(
    device, monkeypatch, kind
):
    c, _g, u = device
    launcher = "example.launcher"
    monkeypatch.setattr(c, "home_component", lambda: (launcher, launcher + ".Home"))
    system_uid(u, launcher)
    bar = inset(0, "Taskbar", kind, "[0,2570][1200,2670]", launcher)
    region = b"    mTouchableInsets=3 mGivenInsetsPending=false\n    touchable region=SkRegion((0,2570,1200,2670))\n"
    u.replies[WINDOWS] = bar + region + layer(1)
    ref = capture(c)["frame"]
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 300, 1300])
    u.replies[WINDOWS] = bar + region.replace(b",2570,", b",200,") + layer(1)
    assert c.dispatch(["game-diagnose"]) == {"check": "taskbar"}
    u.replies[WINDOWS] = bar + region + layer(1)
    system_uid(u, launcher, 1011)
    assert c.dispatch(["game-diagnose"]) == {"check": "taskbar"}
    assert u.released == [1]


@pytest.mark.parametrize(
    "old,new,code",
    [
        (b"StatusBar", b"NotStatusBar", "transition_above"),
        (b"u0 StatusBar", b"u10 StatusBar", "transition_above"),
        (b"com.android.systemui", b"example.overlay", "bar_owner"),
        (b"mOwnerUid=1010", b"mOwnerUid=1011", "bar_owner"),
        (b"ty=STATUS_BAR", b"ty=APPLICATION_OVERLAY", "bar_layout"),
        (b"ty=STATUS_BAR", b"ty=NAVIGATION_BAR", "bar_layout"),
        (b"NOT_FOCUSABLE", b"NOT_FOCUSABLE_SUFFIX", "bar_flags"),
        (
            b"NOT_FOCUSABLE",
            b"LAYOUT_STABLE\n  paramsForRotation:\n   fl=NOT_FOCUSABLE",
            "bar_flags",
        ),
        (b"mObscured=false", b"mObscured=true", "bar_visibility"),
        (b"mViewVisibility=0x0", b"mViewVisibility=0x8", "bar_visibility"),
        (b"mSession=", b"taskId=41 mSession=", "bar_parent"),
        (b"mAttrs=", b"mAnimatingExit=true\n mAttrs=", "bar_parent"),
        (b"mAttrs=", b"mParentWindow=other\n mAttrs=", "bar_parent"),
        (
            b"mAttrs=",
            b"mTouchableInsets=3 mGivenInsetsPending=true\n mAttrs=",
            "bar_region",
        ),
        (b"frame=[0,0]", b"frame=[1,0]", "bar_layout"),
        (b"frame=[0,0][1200,112]", b"frame=[0,0][1200,880]", "bar_layout"),
        (b"isVisible=false", b"isVisible=unknown", "window_transition"),
        (b"mHasSurface=true", b"mHasSurface=false", "window_surface"),
    ],
)
def test_transition_only_trusts_checked_system_edges(device, old, new, code):
    c, _g, u = device
    system_uid(u)
    assert old in inset()
    u.replies[WINDOWS] = inset().replace(old, new) + layer(1)
    assert c.dispatch(["game-diagnose"]) == {"check": code}
    assert c.dispatch(["game-status"]) == {"state": "obstructed"}
    with pytest.raises(c.Refused):
        capture(c)
    assert not u.packets


def test_inset_does_not_authorize_untrusted_or_changed_layers(device):
    c, _g, u = device
    system_uid(u)
    for dump, code in [
        (inset() + inset(1) + layer(2), "bar_layout"),
        (layer(0) + inset(1), "transition_below"),
        (
            inset()
            .replace(b"isVisible=false", b"isVisible=true")
            .replace(b"isOnScreen=true", b"isOnScreen=false")
            + layer(1),
            "detached_above",
        ),
        (
            inset()
            + layer(1)
            + layer(2, b"Window{bbb u0 Unknown}", SYS, 1010, "INPUT_METHOD"),
            "layer_below",
        ),
    ]:
        u.replies[WINDOWS] = dump
        assert c.dispatch(["game-diagnose"]) == {"check": code}
    assert not u.packets


@pytest.mark.parametrize("operation", [1, 2, 3, 4])
def test_handset_ui_denial_is_final_and_discards_the_frame(device, operation):
    # VerifyPlay exercises sensitive and changing UI on the actual Java code.
    # An observer refusal never sends UI attributes or a PNG to the controller.
    c, g, u = device
    ref = capture(c)["frame"]
    u.denied = operation
    request = {
        1: ["game-screen", GAME],
        2: ["game-tap", ref, 100, 100],
        3: ["game-swipe", ref, 110, 150, 200, 300, 240],
        4: activity(),
    }[operation]
    with pytest.raises(c.Refused) as exc:
        c.dispatch(request)
    assert "game" in str(exc.value).lower()
    assert GAME not in str(exc.value) and ref not in str(exc.value)
    assert g._frame is None and u.released == [1, operation]
    with pytest.raises(c.Refused):
        c.dispatch(["game-tap", ref, 100, 100])
    assert u.released == [1, operation]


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
    assert WINDOWS in u.calls and not u.released


@pytest.mark.parametrize(
    "expiry", [b"", b"x" * 7, b"x" * 9, struct.pack(">q", -1), bytes(8)]
)
def test_invalid_handset_clock_proof_never_authorizes_input(device, expiry):
    c, g, u = device
    u.expiry = expiry
    with pytest.raises(c.Refused):
        capture(c)
    assert g._frame is None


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


def test_cli_to_control_and_back(request, tmp_path, monkeypatch, capsys):
    import json

    pytest.importorskip("mcp")
    import android_cli
    import android_mcp

    # MCP evaluates subprocess.Popen type annotations on import. Install
    # the synthetic USB transport only afterwards, even in an isolated run.
    c, _g, u = request.getfixturevalue("device")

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
    response = cli("screenshot", "--output", str(tmp_path / "third.png"))
    assert cli("back", "--frame", response["frame"]) == {"ok": True}
    assert u.packets[-1][5:] == (0, 0, 0, 0, 0)
    assert cli("back", "--frame", response["frame"], code=1)["ok"] is False
    assert u.released == [0, 1, 2, 0, 1, 3, 0, 1, 6]


def return_target(c, u):
    u.replies["pm", "list", "packages", "-i", "--user", "0", c.YUU] = (
        b"package:com.yuurewards.app installer=com.android.vending\n"
    )


def test_return_to_fixed_yuu_once_with_no_game_input(device):
    c, _, u = device
    return_target(c, u)
    ref = capture(c)["frame"]
    assert c.dispatch(["game-status"])["package"] == GAME
    # The handset has already dispatched the switch when its reply arrives.
    u.after = lambda: u.replies.update({FOCUS: b""})
    assert c.dispatch(["game-return-yuu", ref, GAME]) == {"ok": True}
    assert u.released == [1, 0, 7]
    assert u.packets[-1][5:] == (0, 0, 0, 0, 0)
    with pytest.raises(c.Refused):
        c.dispatch(["game-return-yuu", ref, GAME])
    assert not [v for v in u.calls if v[0] in ("am", "cmd")]


@pytest.mark.parametrize(
    "reason",
    [
        "wrong-package",
        "bad-ref",
        "extra",
        "installer",
        "epoch",
        "denied",
        "stale",
        "changed-before",
        "wrong-marker",
        "lost-reply",
        "timeout",
        "private",
    ],
)
def test_return_to_yuu_consumes_even_on_failure(device, reason):
    c, g, u = device
    return_target(c, u)
    ref = capture(c)["frame"]
    request = ["game-return-yuu", ref, GAME]
    if reason == "wrong-package":
        request[-1] = "other.game"
    if reason == "bad-ref":
        request[1] = "0" * 24
    if reason == "extra":
        request.append("store")
    if reason == "installer":
        u.replies["pm", "list", "packages", "-i", "--user", "0", c.YUU] = (
            b"package:com.yuurewards.app installer=com.android.shell\n"
        )
    if reason == "epoch":
        g._frame = g._frame._replace(epoch=0)
    if reason == "denied":
        u.denied = 7
    if reason == "stale":
        u.last_check = lambda: setattr(u, "controls", b"!" * 32)
    if reason == "changed-before":
        u.before = lambda: u.replies.update({FOCUS: b""})
    if reason == "wrong-marker":
        u.return_reply = b"K"
    if reason == "lost-reply":
        u.return_reply = b""
    if reason == "timeout":
        g._frame = g._frame._replace(until=0)
    if reason == "private":
        (c.STATE / "private").touch()
    with pytest.raises(c.Refused):
        c.dispatch(request)
    assert g._frame is None
    with pytest.raises(c.Refused):
        c.dispatch(["game-return-yuu", ref, GAME])
    assert not [v for v in u.calls if v[0] in ("am", "cmd")]
    assert u.released.count(7) <= 1
    assert set(u.released) <= {1, 7}
