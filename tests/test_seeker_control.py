"""Offline Seeker guards. Synthetic ADB replies only."""

import hashlib
import json
import struct
from pathlib import Path
from unittest.mock import MagicMock, Mock, call

import pytest

ROOT = Path(__file__).resolve().parents[1] / "workloads/android"
APP = "com.yuurewards.app"
DISPLAY = b"  init=1200x2670 440dpi cur=1200x2670 app=1200x2670\n"
FOCUS = b"  mCurrentFocus=Window{beef u0 com.yuurewards.app/.Main}\n"
POLICY = b"  KeyguardServiceDelegate\n    showing=false\n    inputRestricted=false\n"
SIZE = b"Physical size: 1200x2670\n"
HOME = "example.launcher"


def window(
    index=0, package=APP, title=None, frame="[0,0][1200,2670]", kind="BASE_APPLICATION"
):
    title = title or package + "/.Main"
    return (
        f"  Window #{index} Window{{beef u0 {title}}}:\n"
        "    mDisplayId=0 rootTaskId=7\n"
        f"    mOwnerUid=10378 showForAllUsers=false package={package} appop=NONE\n"
        f"    mAttrs={{ty={kind} fmt=RGBX_8888}}\n"
        "    mHasSurface=true isReadyForDisplay()=true\n"
        f"    Frames: parent=[0,0][1200,2670] display=[0,0][1200,2670] frame={frame} last={frame}\n"
        "    isOnScreen=true\n    isVisible=true\n"
    ).encode()


def element(label, rid="", *, package=APP, extra="", bounds="[100,100][300,200]"):
    return (
        f'<node package="{package}" text="{label}" resource-id="{rid}" '
        f'clickable="true" enabled="true" bounds="{bounds}" {extra}/>'
    )


def xml(*elements):
    return ('<hierarchy rotation="0">' + "".join(elements) + "</hierarchy>").encode()


@pytest.fixture
def device(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import control

    monkeypatch.setattr(control, "PHYSICAL", True)
    for name in ("STATE", "WEB", "SETUP"):
        path = tmp_path / name
        if name != "SETUP":
            path.mkdir()
        monkeypatch.setattr(control, name, path)
    emulator = Mock(side_effect=AssertionError("unexpected setup"))
    monkeypatch.setattr(control, "initial_setup", emulator)
    replies = {
        ("getprop", "ro.product.model"): b"Seeker\n",
        ("getprop", "ro.build.version.release"): b"15\n",
        ("getprop", "sys.boot_completed"): b"1\n",
        ("wm", "size"): SIZE,
        ("cmd", "package", "list", "packages", "--user", "0", "-s", "-U", HOME): (
            f"package:{HOME} uid:10378\n".encode()
        ),
        ("dumpsys", "window", "policy"): POLICY,
        ("dumpsys", "window", "windows"): window(),
        ("dumpsys", "window", "displays"): DISPLAY + FOCUS,
        ("pm", "list", "packages", APP): ("package:" + APP + "\n").encode(),
        ("pm", "list", "packages", control.STORE): (
            "package:" + control.STORE + "\n"
        ).encode(),
        ("-tt", "uiautomator", "dump", "/dev/tty"): xml(
            element("主頁"),
            element("yuu 玩樂", control.PLAY_TILE),
            element("unrelated-user-value", "unrelated-id", bounds="[4,370][800,1000]"),
        ),
    }

    def run(*cmd, **kwargs):
        assert cmd[0] == "shell"
        if cmd[1] == "input":
            return b""
        if cmd[1:4] == ("cmd", "package", "resolve-activity"):
            if cmd[-1] == "android.intent.category.HOME":
                assert cmd[5:7] == ("--user", "0")
                return f"info\n{HOME}/.Launcher\n".encode()
            assert cmd[-2:] == ("-p", APP)
            return f"{APP}/.Main\n".encode()
        if cmd[1:3] == ("am", "start"):
            assert cmd[-2:] == ("-n", APP + "/.Main")
            return b"Status: ok\n"
        return replies[cmd[1:]]

    monkeypatch.setattr(control, "adb", Mock(side_effect=run))
    return control, replies


def inputs(phone):
    return [c for c in phone.adb.call_args_list if c.args[:2] == ("shell", "input")]


def test_usb_only_status_never_reuses_emulator_or_setup(device):
    phone, replies = device
    assert phone.adb_prefix() == [phone.ADB, "-H", "127.0.0.1", "-P", "5037", "-d"]
    status = phone.dispatch(["status"])
    assert status["viewport"] == [1200, 2670]
    assert status["play_store"] and status["yuu"] and status["booted"]
    assert status["android_version"] == "15" and not status["setup_required"]
    assert not inputs(phone)
    replies["getprop", "ro.product.model"] = b"another"
    with pytest.raises(phone.Refused):
        phone.dispatch(["status"])
    phone.adb.reset_mock()
    (phone.STATE / "private").touch()
    assert phone.dispatch(["status"]) == {"private": True}
    with pytest.raises(phone.Refused):
        phone.dispatch(["ui"])
    phone.adb.assert_not_called()


@pytest.mark.parametrize(
    "key,reply",
    [
        (("wm", "size"), SIZE + b"Override size: 720x1280\n"),
        (("getprop", "ro.product.model"), b"Other\n"),
        (
            ("dumpsys", "window", "policy"),
            POLICY.replace(b"showing=false", b"showing=true"),
        ),
        (
            ("dumpsys", "window", "policy"),
            POLICY.replace(b"inputRestricted=false", b"inputRestricted=true"),
        ),
        (("dumpsys", "window", "policy"), POLICY + POLICY),
        (("dumpsys", "window", "policy"), b""),
        (("dumpsys", "window", "displays"), DISPLAY + FOCUS + FOCUS),
        (("dumpsys", "window", "displays"), DISPLAY + FOCUS.replace(b"u0 ", b"u10 ")),
        (
            ("dumpsys", "window", "displays"),
            DISPLAY.replace(b"cur=1200x2670", b"cur=2670x1200") + FOCUS,
        ),
        (
            ("dumpsys", "window", "displays"),
            DISPLAY + FOCUS.replace(APP.encode(), b"other.private"),
        ),
    ],
)
def test_unverified_screen_blocks_both_paths(device, key, reply):
    phone, replies = device
    replies[key] = reply
    for cmd in (
        ["yuu"],
        ["tap", 200, 150],
        ["ui"],
        ["back"],
        ["home"],
        ["swipe", 100, 500, 200, 600, 300],
    ):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    with pytest.raises(phone.Refused):
        phone.require_operator_screen()
    assert not inputs(phone)
    assert not any(
        "uiautomator" in c.args or "start" in c.args for c in phone.adb.call_args_list
    )


@pytest.mark.parametrize(
    "command",
    [
        ["screen"],
        ["store"],
        ["yuu-apk"],
        ["install"],
        ["text", "abc"],
        ["delete"],
        ["enter"],
        ["tap", 1200, 0],
        ["tap", 0, 2670],
        ["tap", 200, 151],
        ["swipe", 400, 300, 400, 300, 0],
        ["swipe", 400, 300, 402, 303, 500],
        ["swipe", 500, 200, 200, 2670, 300],
        ["swipe", 600, 500, 620, 450, 3001],
    ],
)
def test_no_arbitrary_actions_or_offscreen_input(device, command):
    phone, _ = device
    with pytest.raises(phone.Refused):
        phone.dispatch(command)
    assert not inputs(phone)
    assert not (phone.STATE / "private").exists()


def test_launch_is_explicit_and_never_discloses_other_apps(device):
    phone, replies = device
    replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
        APP.encode() + b"/.Main", HOME.encode() + b"/.Launcher"
    )
    replies["dumpsys", "window", "windows"] = window(
        package=HOME, title=HOME + "/.Launcher"
    )
    assert phone.physical_home(HOME + "/.Launcher")
    assert phone.physical_home(HOME + "/" + HOME + ".Launcher")
    assert not phone.physical_home(HOME + "/.Other")
    assert not phone.physical_home("com.android.launcher3/.Launcher")
    assert phone.dispatch(["yuu"]) == {"requested": "yuu", "foreground": "unknown"}
    assert len([c for c in phone.adb.call_args_list if "start" in c.args]) == 1
    assert not inputs(phone)


def test_scoped_navigation_redacts_unknown_values_and_uses_native_coordinates(device):
    phone, replies = device
    assert phone.dispatch(["yuu"]) == {"requested": "yuu", "foreground": APP}
    rows = phone.dispatch(["ui"])
    assert "unrelated" not in json.dumps(rows)
    assert rows[1]["text"] == "yuu 玩樂" and rows[1]["resource-id"] == phone.PLAY_TILE
    assert phone.dispatch(["tap", 200, 150]) == {"ok": True}
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
        element("Playtime"),
        element("應用程式", "simple-tab-0", bounds="[2,2500][400,2660]"),
        element("進行中", "simple-tab-1", bounds="[400,2500][800,2660]"),
        element("目前沒有符合您玩的遊戲。未公開內容"),
        element("noCampaignsImage"),
    )
    assert phone.dispatch(["tap", 600, 2580]) == {"ok": True}
    assert phone.dispatch(["ui"])[3]["text"] == "目前沒有符合您玩的遊戲"
    assert phone.dispatch(["swipe", 600, 2065, 600, 730, 500]) == {"ok": True}
    assert inputs(phone) == [
        call("shell", "input", "tap", "200", "150"),
        call("shell", "input", "tap", "600", "2580"),
        call("shell", "input", "swipe", "600", "2065", "600", "730", "500"),
    ]


@pytest.mark.parametrize(
    "extra",
    [
        element("驗證碼"),
        element("value", extra='password="true"'),
        element("login"),
        element("anything", package="other.app"),
    ],
)
def test_sensitive_or_mixed_hierarchy_never_reaches_agent(device, extra):
    phone, replies = device
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
        element("主頁"), element("yuu 玩樂", phone.PLAY_TILE), extra
    )
    for cmd in (["tap", 200, 150], ["ui"], ["back"]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not inputs(phone)


def test_changed_focus_while_reading_never_injects_input(device, monkeypatch):
    phone, _ = device
    check = Mock(side_effect=[APP + "/.Main", APP + "/.Another"])
    monkeypatch.setattr(phone, "require_yuu_window", check)
    with pytest.raises(phone.Refused):
        phone.dispatch(["tap", 200, 150])
    assert not inputs(phone)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        window(frame="[0,0][600,2670]"),
        window() + window(1, "example.foreign"),
        window(package="example.overlay", title="Overlay") + window(1),
        window(
            package="com.android.systemui",
            title="NotificationShade",
            kind="NOTIFICATION_SHADE",
        )
        + window(1),
        window(package="example.overlay", title=APP + "/.Main"),
        window().replace(b"mDisplayId=0", b"mDisplayId=1"),
        window().replace(b"mHasSurface=true", b"mHasSurface=false"),
        window().replace(b"isVisible=true", b"isVisible=false"),
        window().replace(b"Window #0", b"Window #1"),
    ],
)
def test_multitasking_and_obscured_surfaces_block_capture_and_input(device, data):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = data
    with pytest.raises(phone.Refused):
        phone.require_operator_screen()
    with pytest.raises(phone.Refused):
        phone.dispatch(["tap", 200, 150])
    assert not inputs(phone)


def test_system_bars_never_receive_touches(device):
    phone, replies = device
    status = window(
        package="com.android.systemui",
        title="StatusBar",
        frame="[0,0][1200,100]",
        kind="STATUS_BAR",
    )
    navigation = window(
        1,
        package="com.android.systemui",
        title="NavigationBar0",
        frame="[0,2580][1200,2670]",
        kind="NAVIGATION_BAR",
    )
    replies["dumpsys", "window", "windows"] = status + navigation + window(2)
    assert phone.require_operator_screen()[0] == APP + "/.Main"
    assert phone.dispatch(["tap", 200, 150]) == {"ok": True}
    for cmd in ([200, 50], [400, 2600]):
        with pytest.raises(phone.Refused):
            phone.gesture("tap", cmd)
    assert inputs(phone) == [call("shell", "input", "tap", "200", "150")]


def taskbar(kind="NAVIGATION_BAR", frame="[0,2570][1200,2670]"):
    return window(package=HOME, title="Taskbar", kind=kind, frame=frame).replace(
        b" fmt=RGBX_8888}",
        b" fmt=TRANSLUCENT\n"
        b"      fl=NOT_FOCUSABLE SLIPPERY\n"
        b"      pfl=NO_MOVE_ANIMATION\n"
        b"      paramsForRotation:\n"
        b"        ROTATION_0={(0,0)(fillx100) ty=NAVIGATION_BAR\n"
        b"          fl=NOT_FOCUSABLE SLIPPERY}}\n"
        b"    mTouchableInsets=3 mGivenInsetsPending=false\n"
        b"    touchable region=SkRegion((0,2570,1200,2670))",
    )


@pytest.mark.parametrize("kind", ["NAVIGATION_BAR", "NAVIGATION_BAR_PANEL"])
def test_system_home_taskbar_is_excluded_from_all_gestures(device, kind):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = taskbar(kind) + window(1)
    assert phone.require_operator_screen()[0] == APP + "/.Main"
    assert phone.dispatch(["tap", 200, 150]) == {"ok": True}
    for action, args in (
        ("tap", [500, 2570]),
        ("swipe", [500, 2600, 500, 900, 200]),
        ("swipe", [500, 900, 500, 2600, 200]),
    ):
        with pytest.raises(phone.Refused, match="window_system_bar"):
            phone.gesture(action, args)
    assert inputs(phone) == [call("shell", "input", "tap", "200", "150")]


@pytest.mark.parametrize(
    "bar",
    [
        taskbar("APPLICATION_OVERLAY"),
        taskbar(frame="[0,700][1200,2670]"),
        taskbar().replace(b"Taskbar", b"Taskbar extra"),
        taskbar().replace(b"u0 Taskbar", b"u10 Taskbar"),
        taskbar().replace(b"10378", b"10379"),
        taskbar().replace(HOME.encode(), b"fake.launcher"),
        taskbar().replace(b"NOT_FOCUSABLE", b"NOT_FOCUSABLE_SUFFIX", 1),
        taskbar().replace(b"0,2570,1200", b"0,10,1200"),
        taskbar().replace(b"SkRegion(", b"unknown("),
        taskbar().replace(b"mGivenInsetsPending=false", b"mGivenInsetsPending=true"),
        taskbar().replace(b"touchable region=", b"missing="),
    ],
)
def test_unknown_launcher_or_intercepting_bar_blocks_input_and_view(device, bar):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = bar + window(1)
    with pytest.raises(phone.Refused):
        phone.require_operator_screen()
    with pytest.raises(phone.Refused):
        phone.dispatch(["tap", 200, 150])
    assert not inputs(phone)


def test_third_party_default_home_cannot_supply_a_taskbar(device):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = taskbar() + window(1)
    replies["cmd", "package", "list", "packages", "--user", "0", "-s", "-U", HOME] = b""
    with pytest.raises(phone.Refused, match="window_other_overlay"):
        phone.require_operator_screen()
    assert not inputs(phone)


def test_unresolved_home_does_not_disclose_a_taskbar(device, monkeypatch):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = taskbar() + window(1)
    monkeypatch.setattr(
        phone, "home_component", Mock(side_effect=phone.Refused(phone.OFF_SCREEN))
    )
    with pytest.raises(phone.Refused, match="window_other_overlay"):
        phone.dispatch(["ui"])
    assert not inputs(phone)


def test_taskbar_default_frame_and_empty_region_are_still_reserved(device):
    phone, replies = device
    for bar in (
        b"".join(
            line
            for line in taskbar().splitlines(keepends=True)
            if not line.strip().startswith((b"mTouchableInsets=", b"touchable region="))
        ),
        taskbar().replace(b"SkRegion((0,2570,1200,2670))", b"SkRegion()"),
    ):
        replies["dumpsys", "window", "windows"] = bar + window(1)
        assert phone.require_operator_screen()[0] == APP + "/.Main"
        with pytest.raises(phone.Refused, match="window_system_bar"):
            phone.gesture("tap", [500, 2570])
    assert not inputs(phone)


@pytest.mark.parametrize("change", ["lock", "switch", "overlay", "uid"])
def test_taskbar_owner_lookup_cannot_authorize_a_stale_gesture(device, change):
    phone, replies = device
    windows = ("dumpsys", "window", "windows")
    replies[windows] = taskbar() + window(1)
    expected = phone.require_operator_screen()
    run = phone.adb.side_effect

    def transition(*args, **kwargs):
        answer = run(*args, **kwargs)
        if args[1:5] == ("cmd", "package", "list", "packages"):
            if change == "lock":
                replies["dumpsys", "window", "policy"] = POLICY.replace(
                    b"false", b"true"
                )
            elif change == "switch":
                replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
                    b"beef", b"abcd"
                )
            elif change == "overlay":
                replies[windows] = window(package="other.app") + window(1)
            else:
                replies[windows] = taskbar().replace(b"10378", b"14444") + window(1)
        return answer

    phone.adb.side_effect = transition
    with pytest.raises(phone.Refused):
        phone.gesture("tap", [200, 150], expected=expected)
    assert not inputs(phone)


@pytest.mark.parametrize("target", ["foreign.app/.Main", APP + "/.LoginActivity"])
@pytest.mark.parametrize("request_name", ["ui", "yuu", "back"])
def test_diagnostics_never_describe_layers_on_other_apps_or_sign_in(
    device, target, request_name
):
    phone, replies = device
    replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
        (APP + "/.Main").encode(), target.encode()
    )
    replies["dumpsys", "window", "windows"] = window(
        package="other.app", kind="INPUT_METHOD"
    ) + window(1, target.split("/")[0], target)
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch([request_name])
    assert str(refused.value) == (
        "window_other_overlay" if target.startswith(APP + "/") else phone.OFF_SCREEN
    )
    assert not any(
        "uiautomator" in c.args or "start" in c.args for c in phone.adb.call_args_list
    )
    assert not inputs(phone)


def test_unobstructed_login_still_directs_agent_to_owner(device):
    phone, replies = device
    title = APP + "/.LoginActivity"
    replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
        (APP + "/.Main").encode(), title.encode()
    )
    replies["dumpsys", "window", "windows"] = window(title=title)
    with pytest.raises(phone.Refused, match="Sign-in window"):
        phone.dispatch(["ui"])
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize(
    "layer",
    [
        window(package="other.app", title="Taskbar", kind="APPLICATION_OVERLAY"),
        window(
            package="other.app",
            title="Taskbar",
            frame="[0,2570][1200,2670]",
            kind="APPLICATION_OVERLAY",
        ),
        window(
            package="com.android.systemui",
            title="Dialog",
            kind="APPLICATION_ATTACHED_DIALOG",
        ),
        window(package="other.app").replace(b"isVisible=true", b"isVisible=false"),
    ],
)
def test_non_chrome_obstructions_have_one_generic_error(device, layer):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = layer + window(1)
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["ui"])
    assert str(refused.value) == "window_other_overlay"
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize("behind", [True, False])
@pytest.mark.parametrize(
    "kind",
    [
        "NAVIGATION_BAR_PANEL",
        "DISPLAY_OVERLAY",
        "PRIVATE_DETAIL",
        "INPUT_METHOD",
        "INPUT_METHOD_DIALOG",
        "APPLICATION_OVERLAY",
        "ACCESSIBILITY_OVERLAY",
        "BASE_APPLICATION",
        "APPLICATION_ATTACHED_DIALOG",
        "TOAST",
    ],
)
@pytest.mark.parametrize("action", ["ui", "yuu", "back"])
def test_unknown_layers_never_reveal_in_activity_sign_in(device, behind, kind, action):
    phone, replies = device
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
        element("登入"), element("", extra='password="true"')
    )
    layer = window(int(behind), "sensitive.package", "private title", kind=kind)
    replies["dumpsys", "window", "windows"] = (
        window(0) + layer if behind else layer + window(1)
    )
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch([action])
    assert str(refused.value) == "window_other_overlay"
    assert not any(
        "uiautomator" in c.args or "start" in c.args for c in phone.adb.call_args_list
    )
    assert not inputs(phone)


def decor(title="ScreenDecorHwcOverlay", kind="NAVIGATION_BAR_PANEL"):
    return window(title=title, package="com.android.systemui", kind=kind).replace(
        b" fmt=RGBX_8888}",
        b" fmt=TRANSLUCENT\n"
        b"      fl=NOT_FOCUSABLE NOT_TOUCHABLE NOT_TOUCH_MODAL SLIPPERY\n"
        b"      pfl=SHOW_FOR_ALL_USERS IS_ROUNDED_CORNERS_OVERLAY TRUSTED_OVERLAY}",
    )


@pytest.mark.parametrize("kind", ["NAVIGATION_BAR_PANEL", "DISPLAY_OVERLAY"])
@pytest.mark.parametrize(
    "title",
    [
        "ScreenDecorHwcOverlay",
        "ScreenDecorOverlay",
        "ScreenDecorOverlayBottom",
        "ScreenDecorOverlayLeft",
        "ScreenDecorOverlayRight",
    ],
)
def test_inert_screen_decoration_cannot_intercept_input(device, title, kind):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = decor(title, kind) + window(1)
    assert phone.require_operator_screen()[0] == APP + "/.Main"
    assert phone.dispatch(["tap", 200, 150]) == {"ok": True}
    assert inputs(phone) == [call("shell", "input", "tap", "200", "150")]


@pytest.mark.parametrize(
    "layer,reason",
    [
        (decor("ScreenDecorOverlayUnrecognized"), "window_panel"),
        (decor("NotificationShade", "NOTIFICATION_SHADE"), "window_shade"),
        (decor("Other", "DISPLAY_OVERLAY"), "window_system_overlay"),
        (
            decor().replace(b"NOT_TOUCHABLE", b"FAKE_NOT_TOUCHABLE"),
            "window_decoration_input",
        ),
        (decor().replace(b"NOT_FOCUSABLE", b""), "window_decoration_input"),
        (
            decor().replace(b"TRUSTED_OVERLAY", b"UNTRUSTED_OVERLAY"),
            "window_decoration_trust",
        ),
        (
            decor().replace(b"IS_ROUNDED_CORNERS_OVERLAY", b""),
            "window_decoration_shape",
        ),
        (
            decor().replace(b"com.android.systemui", b"unrelated.app"),
            "window_other_overlay",
        ),
        (decor(kind="APPLICATION_OVERLAY"), "window_decoration"),
        (
            decor().replace(b"fl=NOT_FOCUSABLE", b"label=NOT_FOCUSABLE"),
            "window_decoration_input",
        ),
        (
            decor().replace(
                b"fl=NOT_FOCUSABLE", b"fl=FOCUSABLE\n      fl=NOT_FOCUSABLE"
            ),
            "window_decoration_input",
        ),
        (decor().replace(b"u0 ", b"u10 "), "window_panel"),
        (
            decor(kind="DISPLAY_OVERLAY").replace(b"NOT_TOUCHABLE", b""),
            "window_decoration_input",
        ),
        (
            decor(kind="DISPLAY_OVERLAY").replace(b"TRUSTED_OVERLAY", b""),
            "window_decoration_trust",
        ),
    ],
)
def test_similar_overlays_are_still_blocked_for_viewer_and_agent(device, layer, reason):
    phone, replies = device
    replies["dumpsys", "window", "windows"] = layer + window(1)
    for action in (
        phone.require_operator_screen,
        lambda: phone.dispatch(["tap", 200, 150]),
    ):
        with pytest.raises(phone.Refused) as refused:
            action()
        assert str(refused.value) == reason
    assert not inputs(phone)
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)


@pytest.mark.parametrize("protected", [False, True])
def test_obstruction_during_dump_takes_priority_over_hierarchy_hint(device, protected):
    phone, replies = device
    original = phone.adb.side_effect

    def arriving(*args, **kwargs):
        if "uiautomator" in args:
            replies["dumpsys", "window", "windows"] = window(
                package="other.app"
            ) + window(1)
            if protected:
                return xml(element("", extra='password="true"'))
        return original(*args, **kwargs)

    phone.adb.side_effect = arriving
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["ui"])
    assert str(refused.value) == "window_other_overlay"
    assert not inputs(phone)


@pytest.mark.parametrize("protected", [False, True])
def test_replacement_during_dump_never_identifies_new_activity(device, protected):
    phone, replies = device
    original = phone.adb.side_effect

    def switch(*args, **kwargs):
        if "uiautomator" in args:
            replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
                b".Main", b".LoginActivity"
            )
            replies["dumpsys", "window", "windows"] = window(
                title=APP + "/.LoginActivity"
            )
            if protected:
                return xml(element("", extra='password="true"'))
        return original(*args, **kwargs)

    phone.adb.side_effect = switch
    with pytest.raises(phone.Refused, match="Cannot verify the foreground window"):
        phone.dispatch(["ui"])
    assert not inputs(phone)


def test_missing_status_bar_visibility_is_a_structural_error(device):
    phone, replies = device
    status = window(
        package="com.android.systemui",
        title="StatusBar",
        kind="STATUS_BAR",
        frame="[0,0][1200,100]",
    )
    replies["dumpsys", "window", "windows"] = status.replace(
        b"isVisible=true", b"missing"
    ) + window(1)
    with pytest.raises(phone.Refused, match="window_visibility"):
        phone.dispatch(["ui"])
    assert not inputs(phone)


def test_non_navigation_page_cannot_receive_keys_or_swipes(device):
    phone, replies = device
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
        element("unrelated-user-value")
    )
    for cmd in (["home"], ["back"], ["swipe", 600, 2065, 600, 730, 500]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not inputs(phone)


def test_no_physical_desktop_resume_without_owner(device):
    phone, _ = device
    marker = phone.STATE / "private"
    marker.touch()
    for action in ("resume", "begin-login", "end-login"):
        with pytest.raises(SystemExit, match="authenticated viewer"):
            phone.private_mode(action)
        assert marker.exists()
    phone.adb.assert_not_called()


def test_only_owner_can_go_back_from_painted_yuu_login(device):
    phone, replies = device
    title = APP + "/.LoginActivity"
    replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
        b".Main", b".LoginActivity"
    )
    replies["dumpsys", "window", "windows"] = window(title=title)
    surface = phone.require_operator_screen()
    with pytest.raises(phone.Refused, match="Sign-in window"):
        phone.dispatch(["back"])
    with pytest.raises(phone.Refused):
        phone.gesture("back", [], expected=(title, b"old"))
    assert not inputs(phone)
    phone.gesture("back", [], expected=surface)
    assert inputs(phone) == [call("shell", "input", "keyevent", "KEYCODE_BACK")]


@pytest.mark.parametrize(
    "cmd",
    [
        ["back"],
        ["home"],
        ["tap", 200, 150],
        ["swipe", 600, 2065, 600, 730, 500],
    ],
)
def test_replaced_window_after_approved_hierarchy_blocks_input(
    device, monkeypatch, cmd
):
    phone, _ = device
    old = (APP + "/.Main", b"first")
    new = (APP + "/.Main", b"replacement")
    monkeypatch.setattr(phone, "unlocked_window", Mock(side_effect=[old, old, new]))
    with pytest.raises(phone.Refused):
        phone.dispatch(cmd)
    assert not inputs(phone)


@pytest.mark.parametrize(
    "action,args",
    [("tap", [200, 150]), ("back", []), ("swipe", [500, 600, 700, 400, 300])],
)
def test_slow_guard_cannot_deliver_expired_gesture(device, action, args):
    phone, _ = device
    surface = phone.require_operator_screen()
    with pytest.raises(phone.Refused, match="expired"):
        phone.gesture(action, args, expected=surface, until=0)
    assert not inputs(phone)


def active_device(phone, replies, monkeypatch):
    replies["getprop", "ro.build.version.release"] = b"16\n"
    replies["dumpsys", "power"] = b"mWakefulness=Awake\n"
    launch = MagicMock()
    proc = launch.return_value
    proc.__enter__.return_value = proc
    proc.stdin.write.side_effect = len
    proc.stdout.read.return_value = b"R"
    proc.communicate.return_value = (b"activity\n", None)
    proc.returncode = proc.poll.return_value = 0
    monkeypatch.setattr(phone.subprocess, "Popen", launch)
    monkeypatch.setattr(phone.select, "select", lambda read, *args: (read, [], []))
    return launch


@pytest.mark.parametrize("fail", [False, True])
def test_display_request_caps_each_probe_and_restores_regular_timeout(
    monkeypatch, fail
):
    monkeypatch.syspath_prepend(str(ROOT))
    import control

    now = [10.0]
    monkeypatch.setattr(control, "PHYSICAL", True)
    monkeypatch.setattr(control, "verify_seeker", Mock())
    monkeypatch.setattr(control.time, "monotonic", lambda: now[0])
    run = Mock(return_value=control.subprocess.CompletedProcess([], 0, stdout=b"ok"))
    monkeypatch.setattr(control.subprocess, "run", run)

    def signal():
        control.adb("shell", "uiautomator")
        control.adb("shell", "probe", timeout=3)
        now[0] += 17.75
        control.adb("shell", "uiautomator")
        if fail:
            now[0] += 0.25
            control.adb("shell", "expired")
        return {"ok": True}

    monkeypatch.setattr(control, "display_signal", signal)
    if fail:
        with pytest.raises(control.Refused, match="expired"):
            control.display_request()
    else:
        assert control.display_request() == {"ok": True}
    control.adb("shell", "uiautomator")
    assert [c.kwargs["timeout"] for c in run.call_args_list] == [18, 3, 0.25, 45]


@pytest.mark.parametrize("view", ["home", "catalog"])
def test_activity_runs_reviewed_one_shot_only_for_public_yuu(device, monkeypatch, view):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    if view == "catalog":
        replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
            element("Playtime"),
            element("應用程式", "simple-tab-0"),
            element("進行中", "simple-tab-1"),
        )
    assert phone.dispatch(["keep-awake"]) == {"ok": True}
    launch.assert_called_once()
    (argv,) = launch.call_args.args
    assert argv[:-1] == [*phone.adb_prefix(), "shell", "-T"]
    assert argv[-1].count("app_process") == 1
    assert "homelab.android.SeekerDisplay" in argv[-1]
    assert "settings " not in argv[-1] and "input " not in argv[-1]
    opts = launch.call_args.kwargs
    dex = (ROOT / "SeekerDisplay.dex").read_bytes()
    assert f"dd bs=1 count={len(dex)}" in argv[-1]
    assert "timeout 15 app_process" in argv[-1]
    assert opts["stdin"] == opts["stdout"] == phone.subprocess.PIPE
    assert opts["stderr"] == phone.subprocess.DEVNULL and opts["bufsize"] == 0
    proc = launch.return_value
    proc.stdin.write.assert_called_once_with(dex)
    proc.stdout.read.assert_called_once_with(1)
    proc.communicate.assert_called_once_with(input=b"\x01", timeout=5)
    assert sum("uiautomator" in c.args for c in phone.adb.call_args_list) == 2
    assert not inputs(phone)


@pytest.mark.parametrize(
    "reason",
    [
        "private",
        "screen-off",
        "unknown-power",
        "locked",
        "wrong-version",
        "obscured",
        "other-app",
        "password",
        "unknown-ui",
        "switched",
        "timeout",
        "wrong-bytes",
        "client-argument",
    ],
)
def test_activity_guard_has_no_persistent_or_unverified_effect(
    device, monkeypatch, reason
):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    command = ["keep-awake"]
    if reason == "private":
        (phone.STATE / "private").touch()
    elif reason == "screen-off":
        replies["dumpsys", "power"] = b"mWakefulness=Asleep\n"
    elif reason == "unknown-power":
        replies["dumpsys", "power"] = b""
    elif reason == "locked":
        replies["dumpsys", "window", "policy"] = POLICY.replace(b"false", b"true")
    elif reason == "wrong-version":
        replies["getprop", "ro.build.version.release"] = b"15\n"
    elif reason == "obscured":
        replies["dumpsys", "window", "windows"] = window(package="other.app") + window(
            1
        )
    elif reason == "other-app":
        replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
            APP.encode(), b"private.app"
        )
    elif reason == "password":
        replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
            element("登入", extra='password="true"')
        )
    elif reason == "unknown-ui":
        replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(element("unknown"))
    elif reason == "switched":
        monkeypatch.setattr(
            phone, "require_yuu_window", Mock(side_effect=[("a", b"1"), ("b", b"2")])
        )
    elif reason == "timeout":
        monkeypatch.setattr(phone.time, "monotonic", Mock(side_effect=[0, 100]))
    elif reason == "wrong-bytes":
        monkeypatch.setattr(phone, "DISPLAY_DEX", phone.STATE / "untrusted.dex")
        phone.DISPLAY_DEX.write_bytes(b"not the approved build")
    elif reason == "client-argument":
        command.append("app_process")
    with pytest.raises(phone.Refused):
        phone.dispatch(command)
    launch.assert_not_called()
    assert not inputs(phone)
    if reason in ("locked", "screen-off", "unknown-power"):
        assert not any(
            "displays" in c.args or "uiautomator" in c.args
            for c in phone.adb.call_args_list
        )


@pytest.mark.parametrize("code,out", [(0, b""), (1, b"activity\n"), (0, b"unknown\n")])
def test_activity_missing_ack_is_not_replayed(device, monkeypatch, code, out):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    launch.return_value.communicate.return_value = (out, None)
    launch.return_value.returncode = code
    with pytest.raises(phone.Refused, match="activity"):
        phone.dispatch(["keep-awake"])
    launch.assert_called_once()
    assert not inputs(phone)


@pytest.mark.parametrize(
    "failure",
    [
        "wrong-byte",
        "not-ready",
        "short-write",
        "power",
        "switch",
        "tab",
        "sign-in",
        "expired",
        "broken-pipe",
        "locked",
    ],
)
def test_new_window_or_unconfirmed_helper_receives_no_release(
    device, monkeypatch, failure
):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    proc = launch.return_value
    proc.poll.return_value = None
    if failure == "not-ready":
        monkeypatch.setattr(phone.select, "select", lambda *args: ([], [], []))
        proc.wait.side_effect = phone.subprocess.TimeoutExpired("adb", 2)
    elif failure == "short-write":
        proc.stdin.write.side_effect = lambda data: len(data) - 1
    elif failure == "broken-pipe":
        proc.stdin.write.side_effect = BrokenPipeError()
    elif failure == "expired":
        monkeypatch.setattr(phone.time, "monotonic", Mock(side_effect=[0, 1, 2, 18]))

    def ready(size):
        if failure == "switch":
            replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
                b"beef", b"abcd"
            )
            replies["dumpsys", "window", "windows"] = window().replace(b"beef", b"abcd")
        if failure == "tab":
            replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
                element("Playtime"),
                element("應用程式", "simple-tab-0"),
                element("進行中", "simple-tab-1"),
            )
        if failure == "sign-in":
            replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(element("登入"))
        if failure == "locked":
            replies["dumpsys", "window", "policy"] = POLICY.replace(b"false", b"true")
        if failure == "power":
            replies["dumpsys", "power"] = b"mWakefulness=Asleep\n"
        return b"x" if failure == "wrong-byte" else b"R"

    proc.stdout.read.side_effect = ready
    with pytest.raises(phone.Refused):
        phone.dispatch(["keep-awake"])
    proc.communicate.assert_not_called()
    proc.stdin.close.assert_called_once_with()
    proc.wait.assert_called_once_with(timeout=2)
    if failure == "not-ready":
        proc.kill.assert_called_once_with()
    else:
        proc.kill.assert_not_called()
    assert not inputs(phone)


@pytest.mark.parametrize(
    "asleep,after,policy,woke,state",
    [
        (True, False, POLICY, True, "awake"),
        (True, False, POLICY.replace(b"false", b"true"), True, "local_unlock_required"),
        (
            False,
            False,
            POLICY.replace(b"false", b"true"),
            False,
            "local_unlock_required",
        ),
        (False, False, POLICY, False, "awake"),
        (None, False, POLICY, False, "check_display"),
        (True, None, POLICY, True, "check_display"),
        (True, True, POLICY, True, "check_display"),
        (False, False, b"", False, "check_display"),
        (False, False, POLICY + POLICY, False, "check_display"),
        (
            True,
            False,
            POLICY.replace(b"showing=false", b"showing=true"),
            True,
            "check_display",
        ),
    ],
)
def test_resume_never_touches_lock_screen_or_reads_task(
    device, monkeypatch, asleep, after, policy, woke, state
):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    replies["dumpsys", "window", "policy"] = policy
    monkeypatch.setattr(phone, "display_asleep", Mock(side_effect=[asleep, after]))
    monkeypatch.setattr(phone.time, "sleep", Mock())
    assert phone.dispatch(["resume-yuu"]) == {"woke": woke, "state": state}
    launch.assert_not_called()
    assert inputs(phone) == (
        [call("shell", "input", "keyevent", "KEYCODE_WAKEUP")] if woke else []
    )
    for c in phone.adb.call_args_list:
        assert c.args[1] in ("input", "getprop", "wm") or c.args[1:] == (
            "dumpsys",
            "window",
            "policy",
        )


@pytest.mark.parametrize("reason", ["private", "extra-arg", "wrong-handset"])
def test_resume_only_for_active_verified_phone(device, monkeypatch, reason):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    replies["dumpsys", "power"] = b"mWakefulness=Asleep\n"
    command = ["resume-yuu"]
    if reason == "private":
        (phone.STATE / "private").touch()
    elif reason == "extra-arg":
        command.append("dismiss")
    else:
        replies["getprop", "ro.product.model"] = b"Another\n"
    with pytest.raises(phone.Refused):
        phone.dispatch(command)
    launch.assert_not_called()
    assert not inputs(phone)


@pytest.mark.parametrize(
    "nodes",
    [
        [element("password", package="example.other", extra='password="true"')],
        [element("登入"), element("", package="example.other")],
        [element(""), element("anything", package="example.other")],
    ],
)
def test_mixed_nodes_take_priority_over_sign_in_hints(device, monkeypatch, nodes):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(*nodes)
    for cmd in (["ui"], ["keep-awake"]):
        with pytest.raises(phone.Refused, match="window_mixed_ui"):
            phone.dispatch(cmd)
    launch.assert_not_called()
    assert not inputs(phone)


PLAY_ACTIVITY = APP + "/io.adjoe.sdk.internal.AdjoeActivity"
YUU_MAIN = APP + "/com.dfg.anfield.activity.MainActivity"


def play_layer(index, activity, token, *, kind="BASE_APPLICATION", uid=10378, task=7):
    record = "affe" if activity == PLAY_ACTIVITY else "ca11"
    return (
        window(index, title=activity, kind=kind)
        .replace(b"beef", token)
        .replace(b"rootTaskId=7", f"taskId={task}".encode())
        .replace(b"mOwnerUid=10378", f"mOwnerUid={uid}".encode())
        .replace(
            b"    mHasSurface=true",
            b"      fl=HARDWARE_ACCELERATED LAYOUT_IN_SCREEN\n"
            + f"    mActivityRecord=ActivityRecord{{{record} u0 {activity} t{task}}}\n".encode()
            + b"    mHasSurface=true",
        )
    )


def play_page(device):
    phone, replies = device
    replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS.replace(
        (APP + "/.Main").encode(), PLAY_ACTIVITY.encode()
    )
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(
        element("Playtime", extra='class="android.webkit.WebView"'),
        element(
            "應用程式",
            "simple-tab-0",
            bounds="[0,2250][400,2500]",
            extra='class="android.widget.Button"',
        ),
        element(
            "進行中",
            "simple-tab-1",
            bounds="[400,2250][800,2500]",
            extra='class="android.widget.Button"',
        ),
    )
    return phone, replies


@pytest.mark.parametrize(
    "front,behind", [("BASE_APPLICATION", YUU_MAIN), ("APPLICATION", PLAY_ACTIVITY)]
)
def test_verified_play_activity_can_cover_its_own_base(device, front, behind):
    phone, replies = play_page(device)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind=front
    ) + play_layer(1, behind, b"acdc")
    assert [it["text"] for it in phone.dispatch(["ui"])] == [
        "Playtime",
        "應用程式",
        "進行中",
    ]
    assert phone.dispatch(["tap", 600, 2375]) == {"ok": True}
    assert inputs(phone) == [call("shell", "input", "tap", "600", "2375")]
    with pytest.raises(phone.Refused):
        phone.require_operator_screen()


@pytest.mark.parametrize(
    "reason",
    [
        "different-uid",
        "different-task",
        "other-app",
        "sign-in",
        "spoofed-record",
        "wrong-type",
        "duplicate-activity",
        "missing-flags",
        "not-touchable",
        "non-modal",
        "partial",
        "duplicate-task",
        "extra-base",
        "bad-order",
        "custom-insets",
        "fake-owner",
        "swapped-base",
        "different-token",
        "attached",
        "other-display",
        "task-missing",
    ],
)
def test_playtime_never_accepts_an_unverified_second_surface(device, reason):
    phone, replies = play_page(device)
    front = play_layer(0, PLAY_ACTIVITY, b"beef")
    lower = play_layer(1, YUU_MAIN, b"acdc")
    if reason == "different-uid":
        lower = play_layer(1, YUU_MAIN, b"acdc", uid=10001)
    elif reason == "different-task":
        lower = play_layer(1, YUU_MAIN, b"acdc", task=32)
    elif reason == "other-app":
        lower = window(1, "unknown.example", YUU_MAIN)
    elif reason == "sign-in":
        lower = play_layer(1, APP + "/.SignIn", b"acdc")
    elif reason == "spoofed-record":
        lower = lower.replace(b"ca11 u0", b"ca11 u19")
    elif reason == "wrong-type":
        lower = play_layer(1, YUU_MAIN, b"acdc", kind="APPLICATION_OVERLAY")
    elif reason == "duplicate-activity":
        lower += b"    mActivityRecord=unverified\n"
    elif reason == "missing-flags":
        front = front.replace(b"fl=", b"not_flags=")
    elif reason == "not-touchable":
        front = front.replace(b"fl=", b"fl=NOT_TOUCHABLE ")
    elif reason == "non-modal":
        front = front.replace(b"fl=", b"fl=NOT_TOUCH_MODAL ")
    elif reason == "partial":
        lower = lower.replace(b"frame=[0,0]", b"frame=[10,20]")
    elif reason == "duplicate-task":
        lower = lower.replace(b" taskId=7", b" taskId=7 taskId=3")
    elif reason == "extra-base":
        lower += play_layer(2, YUU_MAIN, b"caca")
    elif reason == "bad-order":
        front, lower = (
            play_layer(0, YUU_MAIN, b"acdc"),
            play_layer(1, PLAY_ACTIVITY, b"beef"),
        )
    elif reason == "custom-insets":
        front += b"    mTouchableInsets=3 mGivenInsetsPending=false\n"
    elif reason == "fake-owner":
        lower = lower.replace(b"package=" + APP.encode(), b"package=other.app")
    elif reason == "swapped-base":
        lower = play_layer(1, PLAY_ACTIVITY, b"acdc")
    elif reason == "different-token":
        lower = lower.replace(b"acdc", b"beef")
    elif reason == "attached":
        lower += b"    mParentWindow=unverified\n"
    elif reason == "other-display":
        lower = lower.replace(b"mDisplayId=0", b"mDisplayId=1")
    elif reason == "task-missing":
        lower = lower.replace(b"taskId=7", b"")
    replies["dumpsys", "window", "windows"] = front + lower
    for cmd in (["ui"], ["tap", 600, 2375]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize(
    "labels",
    [
        [element("主頁"), element("yuu 玩樂", APP + ":id/serviceNameTextView")],
        [element("登入")],
        [element("other")],
    ],
)
def test_playtime_activity_only_reports_verified_play_tabs(device, labels):
    phone, replies = play_page(device)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef"
    ) + play_layer(1, YUU_MAIN, b"acdc")
    replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(*labels)
    for cmd in (["ui"], ["tap", 200, 150], ["back"]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not inputs(phone)


@pytest.mark.parametrize("below", [True, False])
@pytest.mark.parametrize(
    "kind",
    ["INPUT_METHOD", "APPLICATION_OVERLAY", "APPLICATION_ATTACHED_DIALOG", "TOAST"],
)
def test_playtime_only_reports_relative_order_of_unverified_layers(device, below, kind):
    phone, replies = play_page(device)
    app = play_layer(int(not below), PLAY_ACTIVITY, b"beef")
    layer = window(int(below), "private.app", "private title", kind=kind)
    replies["dumpsys", "window", "windows"] = app + layer if below else layer + app
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["ui"])
    assert str(refused.value) == (
        "window_play_background" if below else "window_play_covered"
    )
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize(
    "replacement", ["none", "replaced", "another-task", "other-app"]
)
def test_playtime_base_must_stay_bound_until_input(device, replacement):
    phone, replies = play_page(device)
    windows = ("dumpsys", "window", "windows")
    front = play_layer(0, PLAY_ACTIVITY, b"beef")
    replies[windows] = front + play_layer(1, YUU_MAIN, b"acdc")
    original = phone.adb.side_effect

    def replacing(*args, **kwargs):
        if "uiautomator" in args:
            replies[windows] = {
                "none": front,
                "replaced": front + play_layer(1, YUU_MAIN, b"caca"),
                "another-task": play_layer(0, PLAY_ACTIVITY, b"beef", task=32)
                + play_layer(1, YUU_MAIN, b"acdc", task=32),
                "other-app": front + window(1, "unknown.example"),
            }[replacement]
        return original(*args, **kwargs)

    phone.adb.side_effect = replacing
    with pytest.raises(phone.Refused):
        phone.dispatch(["tap", 600, 2375])
    assert not inputs(phone)


@pytest.mark.parametrize(
    "cmd", [["home"], ["back"], ["swipe", 600, 2065, 600, 730, 500]]
)
def test_layered_playtime_has_no_global_navigation(device, cmd):
    phone, replies = play_page(device)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind="APPLICATION"
    ) + play_layer(1, PLAY_ACTIVITY, b"face")
    with pytest.raises(phone.Refused):
        phone.dispatch(cmd)
    assert not inputs(phone)


def test_playtime_window_and_its_base_require_the_same_activity_instance(device):
    phone, replies = play_page(device)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind="APPLICATION"
    ) + play_layer(1, PLAY_ACTIVITY, b"face").replace(b"affe u0", b"1234 u0")
    for cmd in (["ui"], ["tap", 600, 2375]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize("below", [True, False])
@pytest.mark.parametrize(
    "bad",
    ["missing-record", "wrong-uid", "wrong-user", "no-task", "hidden", "extra-focus"],
)
def test_unverified_playtime_title_does_not_disclose_a_window_position(
    device, below, bad
):
    phone, replies = play_page(device)
    app = play_layer(int(not below), PLAY_ACTIVITY, b"beef")
    if bad == "missing-record":
        app = app.replace(b"mActivityRecord=", b"noRecord=")
    elif bad == "wrong-uid":
        app = app.replace(b"mOwnerUid=10378", b"mOwnerUid=1000")
    elif bad == "wrong-user":
        app = app.replace(b"affe u0", b"affe u10")
    elif bad == "no-task":
        app = app.replace(b"taskId=7", b"")
    elif bad == "hidden":
        app = app.replace(b"isVisible=true", b"isVisible=false")
    elif bad == "extra-focus":
        app += play_layer(2, PLAY_ACTIVITY, b"beef")
    layer = window(
        int(below), "hidden.app", "private title", kind="APPLICATION_OVERLAY"
    )
    replies["dumpsys", "window", "windows"] = app + layer if below else layer + app
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["ui"])
    assert not str(refused.value).startswith("window_play_")
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert not inputs(phone)


def test_verified_playtime_layer_omits_unknown_control_metadata(device):
    phone, replies = play_page(device)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind="APPLICATION"
    ) + play_layer(1, PLAY_ACTIVITY, b"face")
    for_ui = ("-tt", "uiautomator", "dump", "/dev/tty")
    replies[for_ui] = replies[for_ui].replace(
        b"</hierarchy>",
        element("unverified account label", bounds="[1,10][111,999]").encode()
        + b"</hierarchy>",
    )
    assert [it["text"] for it in phone.dispatch(["ui"])] == [
        "Playtime",
        "應用程式",
        "進行中",
    ]
    assert not inputs(phone)


@pytest.mark.parametrize("switch_tabs", [False, True])
def test_verified_playtime_layer_allows_only_a_rechecked_display_signal(
    device, monkeypatch, switch_tabs
):
    phone, replies = play_page(device)
    launch = active_device(phone, replies, monkeypatch)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind="APPLICATION"
    ) + play_layer(1, PLAY_ACTIVITY, b"face")
    if switch_tabs:
        ui = ("-tt", "uiautomator", "dump", "/dev/tty")
        tabs = replies[ui]

        def page(first, second):
            return tabs.replace(
                b"</hierarchy>",
                (element(first) + element(second) + "</hierarchy>").encode(),
            )

        replies[ui] = page("noCampaignsImage", "目前沒有符合您玩的遊戲")

        def switch_on_ready(size):
            assert size == 1
            replies[ui] = page("準備好賺取了嗎？", "打開目錄")
            return b"R"

        launch.return_value.stdout.read.side_effect = switch_on_ready
    assert phone.dispatch(["keep-awake"]) == {"ok": True}
    launch.return_value.communicate.assert_called_once_with(input=b"\x01", timeout=5)
    assert sum("uiautomator" in c.args for c in phone.adb.call_args_list) == 2
    assert not inputs(phone)


def game_probe(device, monkeypatch, response=b"candidate example.game\n"):
    phone, replies = device
    replies["getprop", "ro.build.version.release"] = b"16\n"
    run = Mock(return_value=phone.subprocess.CompletedProcess([], 0, stdout=response))
    monkeypatch.setattr(phone.subprocess, "run", run)
    return phone, replies, run


def test_recent_game_never_queries_the_emulator(device, monkeypatch):
    phone, _, run = game_probe(device, monkeypatch)
    monkeypatch.setattr(phone, "PHYSICAL", False)
    with pytest.raises(phone.Refused, match="Game check unavailable"):
        phone.dispatch(["recent-game"])
    phone.adb.assert_not_called()
    run.assert_not_called()


@pytest.mark.parametrize("boot", [b"", b"0\n", b"1\n0\n", b"true\n"])
def test_recent_game_requires_completed_boot_before_checking_trust(
    device, monkeypatch, boot
):
    phone, replies, run = game_probe(device, monkeypatch, b"device_locked\n")
    replies["getprop", "sys.boot_completed"] = boot
    with pytest.raises(phone.Refused, match="Game check unavailable"):
        phone.dispatch(["recent-game"])
    run.assert_not_called()
    assert all(c.args[1] in ("getprop", "wm") for c in phone.adb.call_args_list)


@pytest.mark.parametrize(
    "reply,expected",
    [
        (
            b"candidate example.game\n",
            {"state": "candidate", "package": "example.game"},
        ),
        (b"none\n", {"state": "none"}),
        (b"ambiguous\n", {"state": "ambiguous"}),
        (b"unavailable\n", {"state": "unavailable"}),
        (b"device_locked\n", {"state": "device_locked"}),
    ],
)
def test_one_recent_game_is_a_fixed_metadata_query(
    device, monkeypatch, reply, expected
):
    phone, _, run = game_probe(device, monkeypatch, reply)
    assert phone.dispatch(["recent-game"]) == expected
    run.assert_called_once()
    argv = run.call_args.args[0]
    assert argv[:-1] == [*phone.adb_prefix(), "shell", "-T"]
    script = argv[-1]
    dex = (ROOT / "SeekerGame.dex").read_bytes()
    assert run.call_args.kwargs["input"] == dex
    assert run.call_args.kwargs["stderr"] == phone.subprocess.DEVNULL
    assert 0 < run.call_args.kwargs["timeout"] <= 20
    assert script.count("app_process") == 1 and "homelab.android.SeekerGame" in script
    assert phone.GAME_DIGEST in script and f"dd bs=1 count={len(dex)}" in script
    assert all(
        term not in script
        for term in (
            "example.game",
            "uiautomator",
            "screencap",
            "input ",
            "am start",
            "settings ",
        )
    )
    assert not inputs(phone)
    assert all(c.args[1] in ("getprop", "wm") for c in phone.adb.call_args_list)


@pytest.mark.parametrize(
    "reply",
    [
        b"",
        b"none",
        b"none\nextra\n",
        b"device_locked example.game\n",
        b"device_locked\ncandidate example.game\n",
        b"candidate other.app\ncandidate example.game\n",
        b"candidate bad;command\n",
        b"candidate com..example\n",
        b"candidate example.1app\n",
        b"candidate com.yuurewards.app\n",
        b"candidate com.android.vending\n",
        b"candidate android.test\n",
        b"candidate x." + b"a" * 159 + b"\n",
        b"candidate example.game\xff\n",
    ],
)
def test_recent_game_never_returns_malformed_or_multiple_rows(
    device, monkeypatch, reply
):
    phone, _, run = game_probe(device, monkeypatch, reply)
    with pytest.raises(phone.Refused) as err:
        phone.dispatch(["recent-game"])
    assert str(err.value) == "Game check unavailable."
    run.assert_called_once()
    assert not inputs(phone)


@pytest.mark.parametrize(
    "case",
    [
        "invalid",
        "private",
        "login",
        "active",
        "changed",
        "unknown",
        "timeout",
        "failure",
    ],
)
def test_recent_game_refuses_changes_to_fixed_operation(device, monkeypatch, case):
    phone, replies, run = game_probe(device, monkeypatch)
    request = ["recent-game"]
    if case == "invalid":
        request.append("example.game")
    elif case in ("private", "login"):
        (phone.STATE / case).touch()
    elif case == "active":
        (phone.WEB / "active").touch()
    elif case == "changed":
        monkeypatch.setattr(phone, "GAME_DEX", phone.STATE / "untrusted.dex")
        phone.GAME_DEX.write_bytes(b"other")
    elif case == "unknown":
        replies["getprop", "ro.build.version.release"] = b"17\n"
    elif case == "timeout":
        run.side_effect = phone.subprocess.TimeoutExpired("sensitive", 20)
    elif case == "failure":
        run.return_value.returncode = 1
    with pytest.raises(phone.Refused) as err:
        phone.dispatch(request)
    assert "sensitive" not in str(err.value)
    assert run.call_count == int(case in ("timeout", "failure"))
    assert not inputs(phone)


PLAY_GAMES = b"games 2\nexample.one 10401 1000 example.one.Main\norg.other.game 10402 1234 org.engine.Launcher\n"


def game_list_page(device, monkeypatch, response=PLAY_GAMES):
    phone, replies, run = game_probe(play_page(device), monkeypatch, response)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", kind="APPLICATION"
    ) + play_layer(1, PLAY_ACTIVITY, b"face")
    monkeypatch.setattr(phone, "_choice", None)
    return phone, replies, run


def web_tabs(
    *, prefix="", title=True, help_tab=True, labels=("應用程式", "進行中", "幫助")
):
    parts = (
        [element("Playtime", extra='class="android.webkit.WebView"')] if title else []
    )
    for i, label in enumerate(labels[: 3 if help_tab else 2]):
        x = i * 400
        owner = element(
            "",
            f"{prefix}simple-tab-{i}",
            bounds=f"[{x},2250][{x + 400},2500]",
            extra='class="android.widget.Button"',
        )
        child = element(
            label,
            bounds=f"[{x + 40},2300][{x + 360},2470]",
            extra='class="android.widget.TextView"',
        ).replace('clickable="true"', 'clickable="false"')
        parts.append(owner[:-2] + ">" + child + "</node>")
    return xml(*parts)


def rounded_tabs(**kwargs):
    """Adjacent CSS boxes enclosed before scaling to Seeker pixels."""
    return (
        web_tabs(**kwargs)
        .replace(b"[400,2500]", b"[402,2500]")
        .replace(b"[400,2250]", b"[399,2250]")
        .replace(b"[800,2500]", b"[801,2500]")
        .replace(b"[800,2250]", b"[798,2250]")
    )


@pytest.mark.parametrize(
    "page",
    [
        web_tabs(help_tab=False),
        web_tabs(prefix=APP + ":id/"),
        web_tabs(title=False),
        web_tabs(labels=("Apps", "In progress", "Help")),
        rounded_tabs(title=False),
        rounded_tabs(help_tab=False),
        rounded_tabs(prefix=APP + ":id/"),
        rounded_tabs(labels=("Apps", "In Progress", "Help")),
        rounded_tabs().replace(b"[399,2250]", b"[398,2250]"),
        rounded_tabs().replace(b"[399,2250]", b"[401,2250]"),
    ],
)
def test_scoped_webview_markers_confirm_game_choice_but_never_a_tap(
    device, monkeypatch, page
):
    phone, replies, run = game_list_page(device, monkeypatch)
    play_edges(replies, play_edge())
    replies[NAV_UI] = page
    for request in (["ui"], ["tap", 200, 2375], ["back"]):
        with pytest.raises(phone.Refused):
            phone.dispatch(request)
    helper = game_helper(phone, replies, monkeypatch)
    games = phone.dispatch(["play-games"])
    assert games["packages"] == ["example.one", "org.other.game"]
    assert phone.dispatch(["play-start", "example.one", games["selection"]]) == {
        "ok": True
    }
    assert run.call_count == 2 and helper.call_count == 1
    assert not inputs(phone) and not starts(phone)


@pytest.mark.parametrize(
    "page,reason",
    [
        (xml(element("unrecognized-private-value")), "play_no_tabs"),
        (xml(element("Playtime")), "play_title_only"),
        (xml(element("應用程式"), element("進行中")), "play_labels_only"),
        (web_tabs(prefix="unrelated:id/"), "play_labels_only"),
        (web_tabs(title=False, help_tab=False), "play_title_missing"),
        (web_tabs().replace(b"simple-tab-0", b"unrelated"), "play_tabs_partial"),
        (web_tabs().replace(b"simple-tab-1", b"simple-tab-0"), "play_tabs_ambiguous"),
        (web_tabs().replace(b"[440,2300]", b"[140,2300]"), "play_tabs_bounds"),
        (web_tabs().replace(b"[400,2250]", b"[220,2250]"), "play_tabs_overlap"),
        (web_tabs().replace(b"[400,2250]", b"[500,2230]"), "play_tabs_bounds"),
        (rounded_tabs().replace(b"[399,2250]", b"[397,2250]"), "play_tabs_overlap"),
        (rounded_tabs().replace(b"[798,2250]", b"[796,2250]"), "play_tabs_overlap"),
        (rounded_tabs().replace(b"[798,2250]", b"[802,2250]"), "play_tabs_overlap"),
        (rounded_tabs().replace(b"[0,2250]", b"[1,2250]"), "play_tabs_inset"),
        (rounded_tabs().replace(b"[1200,2500]", b"[1199,2500]"), "play_tabs_inset"),
        (
            rounded_tabs()
            .replace(b"[0,2250]", b"[4,2250]")
            .replace(b"[1200,2500]", b"[1196,2500]"),
            "play_tabs_inset",
        ),
        (
            rounded_tabs(help_tab=False).replace(b"[0,2250]", b"[1,2250]"),
            "play_tabs_inset",
        ),
        (rounded_tabs().replace(b"[0,2250]", b"[12,2250]"), "play_tabs_overlap"),
        (rounded_tabs().replace(b"[1200,2500]", b"[1190,2500]"), "play_tabs_overlap"),
        (rounded_tabs().replace(b"[399,2250]", b"[399,2249]"), "play_tabs_row"),
        (rounded_tabs().replace(b"[801,2500]", b"[801,2501]"), "play_tabs_row"),
        (rounded_tabs().replace(b"2250", b"1950"), "play_tabs_position"),
        (rounded_tabs().replace(b"[399,2250]", b"[399,2500]"), "play_tabs_owner_box"),
        (rounded_tabs().replace(b"[440,2300]", b"[440,2470]"), "play_tabs_label_box"),
        (rounded_tabs().replace(b"[440,2300]", b"[398,2300]"), "play_tabs_bounds"),
        (rounded_tabs(title=False, help_tab=False), "play_title_missing"),
        (
            rounded_tabs().replace(b"simple-tab-2", b"simple-tab-0"),
            "play_tabs_ambiguous",
        ),
        (
            web_tabs().replace(b'clickable="false"', b'clickable="true"'),
            "play_tabs_ambiguous",
        ),
        (web_tabs().replace(b'enabled="true"', b'enabled="false"'), "play_tabs_state"),
        (web_tabs(labels=("應用程式", "Help", "進行中")), "play_tabs_labels"),
        (web_tabs(labels=("Apps", "進行中", "Help")), "play_tabs_labels"),
        (web_tabs(labels=("private-value", "進行中", "幫助")), "play_tabs_labels"),
        (
            web_tabs().replace(
                b"</hierarchy>",
                (
                    element("主頁")
                    + element("yuu 玩樂", APP + ":id/serviceNameTextView")
                    + "</hierarchy>"
                ).encode(),
            ),
            "play_tabs_ambiguous",
        ),
    ],
)
def test_public_tab_refusals_do_not_issue_choices(device, monkeypatch, page, reason):
    phone, replies, run = game_list_page(device, monkeypatch)
    replies[NAV_UI] = page
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["play-games"])
    assert str(refused.value) == reason
    assert phone._choice is None and not inputs(phone) and not starts(phone)
    run.assert_not_called()


@pytest.mark.parametrize("stage", ["list", "start", "release"])
def test_rounded_tabs_bind_the_actual_edges(device, monkeypatch, stage):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    original = replies[NAV_UI] = rounded_tabs()
    changed = original.replace(b"[399,2250]", b"[398,2250]")

    def swap(n):
        assert n == 1
        replies[NAV_UI] = changed
        return b"V"

    if stage == "list":

        def metadata(*args, **kwargs):
            replies[NAV_UI] = changed
            return phone.subprocess.CompletedProcess([], 0, stdout=PLAY_GAMES)

        run.side_effect = metadata
        request = ["play-games"]
    else:
        ref = phone.dispatch(["play-games"])["selection"]
        request = ["play-start", "example.one", ref]
        if stage == "start":
            replies[NAV_UI] = changed
        else:
            helper.return_value.stdout.read.side_effect = swap

    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(request)
    assert str(refused.value) == phone.GAME_UNAVAILABLE
    assert phone._choice is None and not starts(phone) and not inputs(phone)
    assert run.call_count == (2 if stage == "release" else 1)
    assert helper.call_count == int(stage == "release")
    helper.return_value.communicate.assert_not_called()


@pytest.mark.parametrize("reason", ["private", "editable", "other-owner", "changed"])
def test_playtime_marker_diagnostics_require_a_public_stable_window(
    device, monkeypatch, reason
):
    phone, replies, run = game_list_page(device, monkeypatch)
    original = phone.adb.side_effect

    def inspect(*cmd, **kwargs):
        if cmd[1:] != NAV_UI:
            return original(*cmd, **kwargs)
        if reason == "changed":
            replies[WINDOWS] = play_layer(0, PLAY_ACTIVITY, b"beef", task=32)
        field = {
            "editable": element(
                "private-value", extra='class="android.widget.EditText"'
            ),
            "other-owner": element("private-value", package="other.app"),
        }.get(reason, element("private-value", extra='password="true"'))
        return web_tabs().replace(b"</hierarchy>", field.encode() + b"</hierarchy>")

    phone.adb.side_effect = inspect
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["play-games"])
    assert (
        str(refused.value)
        == {
            "private": "Password field visible. Use private mode.",
            "editable": "play_tabs_ambiguous",
            "other-owner": "window_mixed_ui",
            "changed": "Cannot verify the foreground window.",
        }[reason]
    )
    assert phone._choice is None and not inputs(phone)
    run.assert_not_called()


@pytest.mark.parametrize(
    "attribute",
    [
        'long-clickable="true"',
        'scrollable="true"',
        'checkable="true"',
        'focusable="true"',
        'focused="true"',
        'checked="true"',
        'editable="true"',
        'class="android.widget.AutoCompleteTextView"',
        'class="android.widget.MultiAutoCompleteTextView"',
        'class="com.google.android.material.textfield.TextInputEditText"',
    ],
)
@pytest.mark.parametrize("resume", [False, True])
def test_playtime_rejects_interactive_children_and_editable_fields(
    device, monkeypatch, attribute, resume
):
    if resume:
        phone, _, _ = trusted_helper(device, monkeypatch, b"AO")
    else:
        phone, _, run = game_list_page(device, monkeypatch)
    original = phone.adb.side_effect

    def inspect(*cmd, **kwargs):
        if cmd[1:] != NAV_UI:
            return original(*cmd, **kwargs)
        if attribute.startswith(("class=", "editable=")):
            field = element("", extra=attribute).encode()
            return web_tabs().replace(b"</hierarchy>", field + b"</hierarchy>")
        return web_tabs().replace(
            b'clickable="false"', b'clickable="false" ' + attribute.encode(), 1
        )

    phone.adb.side_effect = inspect
    with pytest.raises(phone.Refused) as refused:
        phone.dispatch(["resume-trusted-yuu" if resume else "play-games"])
    assert str(refused.value) == (
        "Cannot verify trusted display." if resume else "play_tabs_ambiguous"
    )
    if not resume:
        run.assert_not_called()
    assert not starts(phone) and not inputs(phone) and phone._choice is None


@pytest.mark.parametrize(
    "role",
    [
        b'focusable="true" class="android.widget.SeekBar"',
        b'class="android.widget.SeekBar"',
        b'class="other.Unknown"',
        b"",
    ],
)
def test_tab_child_replacement_prevents_release(device, monkeypatch, role):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    page = replies[NAV_UI] = web_tabs(title=False)
    ref = phone.dispatch(["play-games"])["selection"]

    def replace_child(n):
        assert n == 1
        replies[NAV_UI] = page.replace(b'class="android.widget.TextView"', role, 1)
        return b"V"

    helper.return_value.stdout.read.side_effect = replace_child
    with pytest.raises(phone.Refused, match="play_tabs_ambiguous"):
        phone.dispatch(["play-start", "example.one", ref])
    assert phone._choice is None and not inputs(phone) and not starts(phone)
    assert run.call_count == 2
    helper.return_value.communicate.assert_not_called()


@pytest.mark.parametrize(
    "role",
    [
        b'focusable="true" class="android.widget.SeekBar"',
        b'class="android.widget.SeekBar"',
        b'class="android.widget.Button" long-clickable="true"',
        b'class="android.widget.Button" scrollable="true"',
        b'class="android.widget.Button" checkable="true"',
        b'class="android.widget.Button" selected="invalid"',
        b'class="other.Unknown"',
        b"",
    ],
)
def test_tab_requires_verified_owner_before_listing(device, monkeypatch, role):
    phone, replies, run = game_list_page(device, monkeypatch)
    replies[NAV_UI] = web_tabs(title=False).replace(
        b'class="android.widget.Button"', role, 1
    )
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-games"])
    assert phone._choice is None and not inputs(phone)
    run.assert_not_called()


@pytest.mark.parametrize(
    "old,new",
    [
        (b"android.widget.Button", b"android.widget.SeekBar"),
        (b"android.widget.Button", b"android.view.View"),
        (
            b'class="android.widget.Button"',
            b'class="android.widget.Button" focusable="true"',
        ),
        (b"android.widget.TextView", b"android.view.View"),
        (b"android.webkit.WebView", b"android.widget.SeekBar"),
        (b"android.webkit.WebView", b"android.view.View"),
        *(
            (
                b'class="android.webkit.WebView"',
                b'class="android.webkit.WebView" ' + flag + b'="true"',
            )
            for flag in (
                b"long-clickable",
                b"scrollable",
                b"checkable",
                b"checked",
                b"context-clickable",
                b"dismissable",
            )
        ),
        (b"[100,100][300,200]", b"[100,110][300,200]"),
    ],
)
def test_changed_public_marker_stops_last_release(device, monkeypatch, old, new):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    page = replies[NAV_UI] = web_tabs(help_tab=False)
    ref = phone.dispatch(["play-games"])["selection"]

    def replace_control(n):
        assert n == 1 and old in page
        replies[NAV_UI] = page.replace(old, new, 1)
        return b"V"

    helper.return_value.stdout.read.side_effect = replace_control
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-start", "example.one", ref])
    assert phone._choice is None and not inputs(phone) and not starts(phone)
    assert run.call_count == 2
    helper.return_value.communicate.assert_not_called()


def test_title_proof_never_binds_unrelated_webview_contents(device, monkeypatch):
    phone, replies, run = game_list_page(device, monkeypatch)
    header = element("Playtime", extra='class="android.webkit.WebView"')
    tabs = web_tabs(title=False, help_tab=False)

    def page(text):
        return tabs.replace(
            b'<hierarchy rotation="0">',
            b'<hierarchy rotation="0">'
            + header[:-2].encode()
            + b">"
            + element(text).encode(),
        ).replace(b"</hierarchy>", b"</node></hierarchy>")

    replies[NAV_UI] = page("arbitrary-first-card")
    games = phone.dispatch(["play-games"])
    assert "arbitrary-first-card" not in repr(phone._choice.surface)
    helper = game_helper(phone, replies, monkeypatch)
    replies[NAV_UI] = page("arbitrary-second-card")
    assert phone.dispatch(["play-start", "example.one", games["selection"]]) == {
        "ok": True
    }
    assert run.call_count == 2 and helper.call_count == 1
    assert not starts(phone) and not inputs(phone)


@pytest.mark.parametrize("stage", ["tree", "game-list"])
def test_playtime_read_timeout_has_no_selection_or_private_detail(
    device, monkeypatch, stage
):
    phone, _, run = game_list_page(device, monkeypatch)
    timeout = phone.subprocess.TimeoutExpired("private", 2)
    if stage == "tree":
        monkeypatch.setattr(phone, "read_hierarchy", Mock(side_effect=timeout))
    else:
        run.side_effect = timeout
    with pytest.raises(phone.Refused, match="^Playtime verification timed out[.]$"):
        phone.dispatch(["play-games"])
    assert phone._choice is None and not inputs(phone) and not starts(phone)
    assert phone._display_deadline.get() is None


@pytest.mark.parametrize("when", ["after-list", "before-start", "release"])
def test_playtime_change_invalidates_selection_even_on_same_task(
    device, monkeypatch, when
):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    page = replies[NAV_UI]

    def replace_tabs(result):
        replies[NAV_UI] = page.replace(b"2250", b"2210")
        return result

    if when == "after-list":
        run.side_effect = lambda *a, **k: replace_tabs(run.return_value)
        with pytest.raises(phone.Refused):
            phone.dispatch(["play-games"])
    else:
        ref = phone.dispatch(["play-games"])["selection"]
        if when == "before-start":
            replace_tabs(None)
        else:
            helper.return_value.stdout.read.side_effect = lambda n: replace_tabs(b"V")
        with pytest.raises(phone.Refused):
            phone.dispatch(["play-start", "example.one", ref])
    assert phone._choice is None and not starts(phone) and not inputs(phone)
    helper.return_value.communicate.assert_not_called()


def starts(phone):
    return [
        c.args
        for c in phone.adb.call_args_list
        if c.args[:3] == ("shell", "am", "start")
    ]


@pytest.mark.parametrize(
    "reply,expected",
    [
        (b"count 0\n", {"count": 0}),
        (b"count 1 example.game\n", {"count": 1, "only_package": "example.game"}),
        (b"count 2\n", {"count": 2}),
        (b"count 32\n", {"count": 32}),
    ],
)
def test_game_count_under_cover_has_no_ui_or_launch_authority(
    device, monkeypatch, reply, expected
):
    phone, replies, run = game_list_page(device, monkeypatch, reply)
    overlay = window(0, "other.app")
    replies["dumpsys", "window", "windows"] = overlay + play_layer(
        1, PLAY_ACTIVITY, b"beef"
    )
    key = ("-tt", "uiautomator", "dump", "/dev/tty")
    del replies[key]
    monkeypatch.setattr(phone, "_choice", object())
    assert phone.dispatch(["play-count"]) == expected
    assert phone._choice is None and not starts(phone) and not inputs(phone)
    run.assert_called_once()
    assert run.call_args.args[0][-1].endswith(" homelab.android.SeekerGame --count")
    assert run.call_args.kwargs["input"] == (
        ROOT / "SeekerGame.dex"
    ).read_bytes() + struct.pack(">i", 7)
    with pytest.raises(phone.Refused, match="window_play_covered"):
        phone.dispatch(["play-games"])
    with pytest.raises(phone.Refused, match="window_play_covered"):
        phone.dispatch(["ui"])
    assert run.call_count == 1


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"count 1\n",
        b"count 0 x.y\n",
        b"count 01 x.y\n",
        b"count 2 x.y\n",
        b"count 1 example.bad;cmd\n",
        b"count 33\n",
        b"count 1 com.yuurewards.app\n",
        b"count 1 android.service\n",
        b"count 1 com.google.android.gms\n",
        b"count 1 com.android.vending\n",
        b"count 1 x.y\nextra\n",
        b"count 1 x." + b"a" * 160 + b"\n",
        PLAY_GAMES,
        b"unavailable\n",
    ],
)
def test_bad_game_count_never_yields_choice(device, monkeypatch, data):
    phone, _, _ = game_list_page(device, monkeypatch, data)
    with pytest.raises(phone.Refused, match="Game check unavailable"):
        phone.dispatch(["play-count"])
    assert phone._choice is None and not starts(phone) and not inputs(phone)


@pytest.mark.parametrize(
    "reason",
    [
        "private",
        "operator",
        "arg",
        "emulator",
        "wrong-focus",
        "lost-focus",
        "changed-task",
        "lock",
        "bad-task",
        "version",
        "dex",
    ],
)
def test_game_count_requires_stable_unlocked_play_task(device, monkeypatch, reason):
    phone, replies, run = game_list_page(device, monkeypatch, b"count 1 example.game\n")
    request = ["play-count"]
    if reason == "private":
        (phone.STATE / "private").touch()
    if reason == "operator":
        (phone.WEB / "active").touch()
    if reason == "arg":
        request.append("example.game")
    if reason == "emulator":
        monkeypatch.setattr(phone, "PHYSICAL", False)
    if reason == "wrong-focus":
        replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS
    if reason == "lock":
        replies["dumpsys", "window", "policy"] = POLICY.replace(b"false", b"true")
    if reason == "bad-task":
        replies["dumpsys", "window", "windows"] = play_layer(
            0, PLAY_ACTIVITY, b"beef", task=0
        )
    if reason == "version":
        replies["getprop", "ro.build.version.release"] = b"17\n"
    if reason == "dex":
        monkeypatch.setattr(phone, "GAME_DIGEST", "0" * 64)
    if reason in ("lost-focus", "changed-task"):

        def move(*a, **kw):
            if reason == "lost-focus":
                replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS
            else:
                replies["dumpsys", "window", "windows"] = play_layer(
                    0, PLAY_ACTIVITY, b"beef", task=12
                )
            return run.return_value

        run.side_effect = move
    with pytest.raises(phone.Refused):
        phone.dispatch(request)
    assert run.call_count == int(reason in ("lost-focus", "changed-task"))
    assert phone._choice is None and not starts(phone) and not inputs(phone)


def game_helper(phone, replies, monkeypatch):
    helper = active_device(phone, replies, monkeypatch)
    helper.return_value.stdout.read.return_value = b"V"
    helper.return_value.communicate.return_value = (b"S", None)
    return helper


def test_playtime_only_observes_verified_games_then_launches_one(device, monkeypatch):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    games = phone.dispatch(["play-games"])
    ref = games["selection"]
    assert set(games) == {"packages", "selection"}
    assert games["packages"] == ["example.one", "org.other.game"]
    assert len(ref) == 24 and bytes.fromhex(ref)
    assert not starts(phone) and not inputs(phone)
    assert run.call_count == 1
    assert run.call_args.args[0][-1].endswith(" homelab.android.SeekerGame --installed")
    dex = (ROOT / "SeekerGame.dex").read_bytes()
    assert run.call_args.kwargs["input"] == dex + struct.pack(">i", 7)
    request = ["play-start", "org.other.game", ref]
    monkeypatch.setattr(phone.time, "time_ns", lambda: 10**30)
    assert phone.dispatch(request) == {"ok": True}
    assert run.call_count == 2
    script = helper.call_args.args[0][-1]
    assert script.endswith(" homelab.android.SeekerGame --start")
    assert "org.other.game" not in script and "am start" not in script
    proc = helper.return_value
    packet = proc.stdin.write.call_args.args[0]
    assert packet.startswith(dex)
    task, index, digest = struct.unpack(">iB32s", packet[len(dex) :])
    assert (task, index) == (7, 1)
    release, remaining = struct.unpack(
        ">Bi", proc.communicate.call_args.kwargs["input"]
    )
    assert release == 1 and 0 < remaining <= 60000
    assert digest == hashlib.sha256(PLAY_GAMES).digest()
    with pytest.raises(phone.Refused):
        phone.dispatch(request)
    assert (
        run.call_count == 2
        and helper.call_count == 1
        and not starts(phone)
        and not inputs(phone)
    )


@pytest.mark.parametrize(
    "reason",
    ["overlay", "private-view", "task", "epoch", "expired", "bad-marker", "timeout"],
)
def test_game_release_rechecks_public_ui_after_metadata(device, monkeypatch, reason):
    phone, replies, _ = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    proc = helper.return_value
    ref = phone.dispatch(["play-games"])["selection"]

    def ready(size):
        assert size == 1
        windows = ("dumpsys", "window", "windows")
        if reason == "overlay":
            replies[windows] += window(2, "other.app")
        elif reason == "private-view":
            replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(element("Sign In"))
        elif reason == "task":
            replies[windows] = (
                replies[windows]
                .replace(b"taskId=7", b"taskId=8")
                .replace(b" t7}", b" t8}")
            )
        elif reason == "epoch":
            (phone.STATE / "changed").touch()
        elif reason == "expired":
            now = phone.time.monotonic()
            monkeypatch.setattr(phone.time, "monotonic", lambda: now + 61)
        elif reason == "bad-marker":
            return b"S"
        elif reason == "timeout":
            raise phone.subprocess.TimeoutExpired("synthetic", 5)
        return b"V"

    proc.stdout.read.side_effect = ready
    proc.poll.return_value = None
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-start", "example.one", ref])
    assert phone._choice is None and not starts(phone)
    proc.stdin.close.assert_called_once()
    proc.communicate.assert_not_called()


def test_empty_game_list_does_not_issue_launch_authority(device, monkeypatch):
    phone, _, _ = game_list_page(device, monkeypatch, b"games 0\n")
    assert phone.dispatch(["play-games"]) == {"packages": []}
    assert phone._choice is None and not starts(phone)


def test_game_list_binds_playtime_over_verified_yuu_home(device, monkeypatch):
    phone, replies, run = game_list_page(device, monkeypatch)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef"
    ) + play_layer(1, YUU_MAIN, b"face")
    games = phone.dispatch(["play-games"])
    assert run.call_args.args[0][-1].endswith(
        " homelab.android.SeekerGame --installed-home"
    )
    assert games["packages"] == ["example.one", "org.other.game"]
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef"
    ) + play_layer(1, YUU_MAIN, b"face", task=10)
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-start", "example.one", games["selection"]])
    assert run.call_count == 1 and not starts(phone) and not inputs(phone)


@pytest.mark.parametrize("task", [0, 2147483648, 99999999999])
def test_game_list_rejects_bad_task_without_usb_helper(device, monkeypatch, task):
    phone, replies, run = game_list_page(device, monkeypatch)
    replies["dumpsys", "window", "windows"] = play_layer(
        0, PLAY_ACTIVITY, b"beef", task=task
    )
    with pytest.raises(phone.Refused, match="^Cannot verify Playtime task[.]$"):
        phone.dispatch(["play-games"])
    assert not run.called and not starts(phone)


def test_game_list_rechecks_single_window_task_id(device, monkeypatch):
    phone, replies, run = game_list_page(device, monkeypatch)
    key = ("dumpsys", "window", "windows")
    replies[key] = play_layer(0, PLAY_ACTIVITY, b"beef", task=300)
    ref = phone.dispatch(["play-games"])["selection"]
    assert run.call_args.kwargs["input"].endswith(struct.pack(">i", 300))
    replies[key] = play_layer(0, PLAY_ACTIVITY, b"beef", task=301)
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-start", "example.one", ref])
    assert run.call_count == 1 and not starts(phone)


@pytest.mark.parametrize(
    "reply",
    [
        b"",
        b"games 0",
        b"device_locked\n",
        b"candidate example.one\n",
        b"games 0\n\n",
        PLAY_GAMES.replace(b"games 2", b"games 3"),
        PLAY_GAMES + b"extra\n",
        PLAY_GAMES.replace(b"org.other.game", b"example.one"),
        PLAY_GAMES.replace(b"10402", b"10401"),
        PLAY_GAMES.replace(b"10402", b"1000"),
        PLAY_GAMES.replace(b"org.other.game", b"com.yuurewards.app"),
        PLAY_GAMES.replace(b"org.other.game", b"com.google.android.gms"),
        PLAY_GAMES.replace(b"org.other.game", b"android.test"),
        PLAY_GAMES.replace(b"org.other.game", b"com.android.vending"),
        PLAY_GAMES.replace(b"org.other.game", b"other.game;exit"),
        PLAY_GAMES.replace(b"example.one.Main", b"example.one.$(cmd)"),
        PLAY_GAMES.replace(b"example.one.Main", b"example.one.Main/invalid"),
        PLAY_GAMES.replace(b"org.other.game", b"a." + b"a" * 159),
        PLAY_GAMES.replace(b"example.one.Main", b"app." + b"A" * 252),
        PLAY_GAMES.replace(b" 1234 ", b" -1 "),
        b"games 33\n"
        + b"".join(f"a.b{i} {11000 + i} 123 a.Launcher\n".encode() for i in range(33)),
    ],
)
def test_bad_game_list_never_authorizes_a_launch(device, monkeypatch, reply):
    phone, _, _ = game_list_page(device, monkeypatch, reply)
    with pytest.raises(phone.Refused, match="^Game check unavailable"):
        phone.dispatch(["play-games"])
    assert phone._choice is None and not starts(phone)


@pytest.mark.parametrize(
    "reason",
    [
        "private",
        "emulator",
        "wrong-surface",
        "login",
        "wrong-tab",
        "overlay",
        "argument",
        "mixed",
        "digest",
        "moved-after",
    ],
)
def test_game_selection_checks_public_playtime_and_private_mode(
    device, monkeypatch, reason
):
    phone, replies, run = game_list_page(device, monkeypatch)
    args = ["play-games"]
    key = ("-tt", "uiautomator", "dump", "/dev/tty")
    if reason == "private":
        (phone.STATE / "private").touch()
    if reason == "emulator":
        monkeypatch.setattr(phone, "PHYSICAL", False)
    if reason == "wrong-surface":
        replies["dumpsys", "window", "displays"] = DISPLAY + FOCUS
    if reason == "login":
        replies[key] = xml(element("登入"))
    if reason == "wrong-tab":
        replies[key] = xml(element("Playtime"))
    if reason == "overlay":
        replies["dumpsys", "window", "windows"] += window(2, "other.app")
    if reason == "argument":
        args.append("other.app")
    if reason == "mixed":
        replies[key] = replies[key].replace(APP.encode(), b"other.pkg")
    if reason == "digest":
        monkeypatch.setattr(phone, "GAME_DIGEST", "0" * 64)
    if reason == "moved-after":

        def move(*a, **kw):
            replies[key] = xml(element("password"))
            return run.return_value

        run.side_effect = move
    with pytest.raises(phone.Refused):
        phone.dispatch(args)
    assert run.call_count == int(reason == "moved-after")
    assert phone._choice is None and not starts(phone)


@pytest.mark.parametrize(
    "reason",
    [
        "private",
        "other",
        "bad-ref",
        "invalid",
        "extra",
        "expired",
        "epoch",
        "changed-list",
        "changed-class",
        "new-install",
        "changed-window",
        "replaced",
        "wrong-ui",
        "lost-reply",
    ],
)
def test_explicit_launch_consumes_selection_and_stops_on_change(
    device, monkeypatch, reason
):
    phone, replies, run = game_list_page(device, monkeypatch)
    helper = game_helper(phone, replies, monkeypatch)
    ref = phone.dispatch(["play-games"])["selection"]
    args = ["play-start", "example.one", ref]
    if reason == "private":
        (phone.STATE / "private").touch()
    if reason == "other":
        args[1] = "unrelated.app"
    if reason == "bad-ref":
        args[-1] = "wrong"
    if reason == "invalid":
        args[1] = []
    if reason == "extra":
        args.append("--user")
    if reason == "expired":
        phone._choice = phone._choice._replace(until=0)
    if reason == "epoch":
        phone._choice = phone._choice._replace(epoch=0)
    if reason == "changed-list":
        run.return_value.stdout = b"games 0\n"
    if reason == "changed-class":
        run.return_value.stdout = PLAY_GAMES.replace(
            b"example.one.Main", b"example.one.Other"
        )
    if reason == "new-install":
        run.return_value.stdout = PLAY_GAMES.replace(b" 1000 ", b" 1010 ")
    if reason == "changed-window":
        phone._choice = phone._choice._replace(surface=(PLAY_ACTIVITY, b"stale"))
    if reason == "replaced":
        phone.dispatch(["ui"])
    if reason == "wrong-ui":
        replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(element("Sign In"))
    if reason == "lost-reply":
        helper.return_value.communicate.return_value = (b"", None)
    with pytest.raises(phone.Refused):
        phone.dispatch(args)
    assert phone._choice is None
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-start", "example.one", ref])
    assert helper.return_value.communicate.call_count == int(reason == "lost-reply")
    assert not starts(phone) and not inputs(phone)


def play_edge(index=0, title="StatusBar", token=b"da7a"):
    package = HOME if title == "Taskbar" else "com.android.systemui"
    status = title == "StatusBar"
    return (
        window(
            index,
            package,
            title,
            "[0,0][1200,112]" if status else "[0,2570][1200,2670]",
            "STATUS_BAR" if status else "NAVIGATION_BAR",
        )
        .replace(b"beef", token)
        .replace(b"rootTaskId=7", b"mSession=Session{abc}")
        .replace(
            b"    mHasSurface=true",
            b"      fl=NOT_FOCUSABLE\n"
            b"    mViewVisibility=0x0 mHaveFrame=true mObscured=false\n"
            b"    mHasSurface=true",
        )
        .replace(b"isVisible=true", b"isVisible=false")
    )


def play_edges(replies, *bars):
    replies[
        "cmd",
        "package",
        "list",
        "packages",
        "--user",
        "0",
        "-s",
        "-U",
        "com.android.systemui",
    ] = b"package:com.android.systemui uid:10378\n"
    replies["dumpsys", "window", "windows"] = (
        b"".join(bars)
        + play_layer(len(bars), PLAY_ACTIVITY, b"beef")
        + play_layer(len(bars) + 1, YUU_MAIN, b"acdc")
    )


@pytest.mark.parametrize("title", ["NavigationBar0", "Taskbar"])
def test_playtime_immersive_system_edges_keep_tabs_and_selection(
    device, monkeypatch, title
):
    phone, replies, run = game_list_page(device, monkeypatch)
    play_edges(replies, play_edge(), play_edge(1, title, b"da7b"))
    assert [it["text"] for it in phone.dispatch(["ui"])] == [
        "Playtime",
        "應用程式",
        "進行中",
    ]
    assert phone.dispatch(["play-games"])["packages"] == [
        "example.one",
        "org.other.game",
    ]
    assert phone._choice.surface.over_home
    run.assert_called_once()
    for cmd in (["back"], ["home"], ["swipe", 600, 2065, 600, 730, 500]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    for y in (101, 2600):
        with pytest.raises(phone.Refused):
            phone.require_yuu_window((600, y))
    with pytest.raises(phone.Refused):
        phone.require_operator_screen()
    assert not inputs(phone)
    assert phone.dispatch(["tap", 600, 2375]) == {"ok": True}
    assert inputs(phone) == [call("shell", "input", "tap", "600", "2375")]


@pytest.mark.parametrize(
    "old,new",
    [
        (b"com.android.systemui", b"private.package"),
        (b"10378", b"10379"),
        (b"u0 StatusBar", b"u1 StatusBar"),
        (b"StatusBar", b"OtherPanel"),
        (b"NOT_FOCUSABLE", b"NOT_FOCUSABLE_SUFFIX"),
        (b"ty=STATUS_BAR", b"ty=APPLICATION_OVERLAY"),
        (b"mHasSurface=true", b"mHasSurface=true\n    mHasSurface=false"),
        (b"mViewVisibility=0x0", b"mViewVisibility=0x8"),
        (b"mSession=", b"taskId=8 mSession="),
        (b"isOnScreen=true", b"isOnScreen=false\n    isOnScreen=true"),
        (b"[1200,112]", b"[1200,212]"),
        (b"da7a", b"beef"),
        (b"mAttrs=", b"mAnimatingExit=true\n    mAttrs="),
        (b"mAttrs=", b"mTouchableInsets=3 mGivenInsetsPending=true\n    mAttrs="),
    ],
)
def test_playtime_immersive_impostors_never_expose_ui_or_selection(
    device, monkeypatch, old, new
):
    phone, replies, run = game_list_page(device, monkeypatch)
    assert old in play_edge()
    play_edges(replies, play_edge().replace(old, new))
    for cmd in (["ui"], ["tap", 600, 2375], ["play-games"]):
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    assert phone._choice is None and not inputs(phone)
    run.assert_not_called()


@pytest.mark.parametrize(
    "change", ["duplicate", "changed", "covered", "detached", "tab_missing"]
)
def test_playtime_binds_hidden_edge_and_rechecks_after_uid_lookup(
    device, monkeypatch, change
):
    phone, replies, run = game_list_page(device, monkeypatch)
    play_edges(replies, play_edge())
    original = phone.adb.side_effect
    if change == "duplicate":
        play_edges(replies, play_edge(), play_edge(1, token=b"1234"))
    elif change == "detached":
        play_edges(
            replies,
            play_edge()
            .replace(b"isOnScreen=true", b"isOnScreen=false")
            .replace(b"isVisible=false", b"isVisible=true"),
        )
    elif change == "tab_missing":
        replies["-tt", "uiautomator", "dump", "/dev/tty"] = xml(element("unrecognized"))
    else:

        def update(*args, **kwargs):
            if change == "changed" and "uiautomator" in args:
                play_edges(replies, play_edge(token=b"cafe"))
            if change == "covered" and "com.android.systemui" in args:
                play_edges(replies, window(0, "other.app"))
            return original(*args, **kwargs)

        phone.adb.side_effect = update
    with pytest.raises(phone.Refused):
        phone.dispatch(["play-games"])
    if change == "covered":
        assert not any("uiautomator" in c.args for c in phone.adb.call_args_list)
    run.assert_not_called()
    assert phone._choice is None and not inputs(phone)


COVER_POLICY = POLICY.replace(b"false", b"true") + (
    b"    currentUser=0\n    occluded=false\n    dreaming=false\n"
    b"    enabled=true\n    screenState=SCREEN_STATE_ON\n"
)
COVER_FOCUS = DISPLAY + b"  mCurrentFocus=Window{fabc u0 NotificationShade}\n"
COVER_LAYER = window(
    0, "com.android.systemui", "NotificationShade", kind="NOTIFICATION_SHADE"
).replace(b"beef", b"fabc")
WINDOWS = ("dumpsys", "window", "windows")
DISPLAYS = ("dumpsys", "window", "displays")
GUARD = ("dumpsys", "window", "policy")
NAV_UI = ("-tt", "uiautomator", "dump", "/dev/tty")


def trusted_helper(device, monkeypatch, markers=b"ACD", *, home=False):
    phone, replies = device
    launch = active_device(phone, replies, monkeypatch)
    proc = launch.return_value
    replies[
        "cmd",
        "package",
        "list",
        "packages",
        "--user",
        "0",
        "-s",
        "-U",
        "com.android.systemui",
    ] = b"package:com.android.systemui uid:10378\n"
    replies[GUARD] = COVER_POLICY
    replies[DISPLAYS] = COVER_FOCUS
    replies[WINDOWS] = COVER_LAYER
    if markers.startswith(b"S"):
        replies["dumpsys", "power"] = b"mWakefulness=Asleep\n"

    def wake(delay):
        assert delay == 0.5
        replies["dumpsys", "power"] = b"mWakefulness=Awake\n"

    monkeypatch.setattr(phone.time, "sleep", wake)
    events = iter(bytes([m]) for m in markers)

    def read(n):
        assert n == 1
        status = next(events, b"")
        if status in (b"D", b"O"):
            replies[GUARD] = POLICY
            if home:
                replies[DISPLAYS] = DISPLAY + FOCUS.replace(
                    (APP + "/.Main").encode(), YUU_MAIN.encode()
                )
                replies[WINDOWS] = play_layer(0, YUU_MAIN, b"beef")
            else:
                play_page(device)
                replies[WINDOWS] = play_layer(0, PLAY_ACTIVITY, b"beef")
        return status

    proc.stdout.read.side_effect = read
    proc.communicate.return_value = (
        b"" if markers in (b"L", b"U") else struct.pack(">Q", 14 if home else 15),
        None,
    )
    return phone, replies, launch


def released(launch):
    return [c.args[0] for c in launch.return_value.stdin.write.call_args_list[1:]]


@pytest.mark.parametrize("marker", [b"L", b"U"])
@pytest.mark.parametrize("asleep", [False, True])
def test_trusted_resume_stops_before_wake_or_task_if_unverified(
    device, monkeypatch, marker, asleep
):
    phone, replies, launch = trusted_helper(device, monkeypatch, marker)
    if asleep:
        replies["dumpsys", "power"] = b"mWakefulness=Asleep\n"
    assert phone.dispatch(["resume-trusted-yuu"]) == {
        "woke": False,
        "state": "local_unlock_required" if marker == b"L" else "check_display",
        "cover_dismissed": False,
    }
    launch.assert_called_once()
    cmd = launch.call_args.args[0]
    assert cmd[:-1] == [*phone.adb_prefix(), "shell", "-T"]
    assert cmd[-1].endswith(" homelab.android.SeekerDisplay --trusted-resume")
    assert launch.return_value.stdin.write.call_args_list == [
        call((ROOT / "SeekerDisplay.dex").read_bytes())
    ]
    assert launch.call_args.kwargs["stderr"] == phone.subprocess.DEVNULL
    assert not inputs(phone)
    assert not any(
        c.args[1:] in (WINDOWS, DISPLAYS, GUARD, NAV_UI)
        for c in phone.adb.call_args_list
    )


@pytest.mark.parametrize("markers", [b"SCD", b"ACD", b"AO", b"SO"])
@pytest.mark.parametrize("home", [True, False])
def test_trusted_resume_requests_os_once_and_verifies_clear(
    device, monkeypatch, markers, home
):
    phone, replies, launch = trusted_helper(device, monkeypatch, markers, home=home)
    replies[WINDOWS] = play_edge(0).replace(
        b"isVisible=false", b"isVisible=true"
    ) + COVER_LAYER.replace(b"#0 ", b"#1 ")
    assert phone.dispatch(["resume-trusted-yuu"]) == {
        "woke": markers[0:1] == b"S",
        "state": "verified_yuu",
        "cover_dismissed": b"C" in markers,
    }
    assert inputs(phone) == (
        [call("shell", "input", "keyevent", "KEYCODE_WAKEUP")]
        if markers.startswith(b"S")
        else []
    )
    assert released(launch) == ([b"\x01", b"\x02"] if b"C" in markers else [b"\x01"])
    assert sum(c.args[1:] == NAV_UI for c in phone.adb.call_args_list) == 1
    assert phone._display_deadline.get() is None


@pytest.mark.parametrize(
    "problem",
    [
        "private",
        "extra",
        "emulator",
        "wrong_model",
        "wrong_version",
        "not_booted",
        "digest",
        "power",
        "late",
        "malformed",
        "lost",
        "still_showing",
        "other_task",
        "other_page",
        "no_dismissal_ack",
        "bad_length",
    ],
)
def test_trusted_resume_all_errors_fail_closed(device, monkeypatch, problem, tmp_path):
    phone, replies, launch = trusted_helper(
        device, monkeypatch, b"AC" if problem == "no_dismissal_ack" else b"ACD"
    )
    proc = launch.return_value
    cmd = ["resume-trusted-yuu"]
    if problem == "private":
        (phone.STATE / "private").touch()
    elif problem == "extra":
        cmd.append("other")
    elif problem == "emulator":
        monkeypatch.setattr(phone, "PHYSICAL", False)
    elif problem == "wrong_model":
        replies["getprop", "ro.product.model"] = b"other"
    elif problem == "wrong_version":
        replies["getprop", "ro.build.version.release"] = b"15"
    elif problem == "not_booted":
        replies["getprop", "sys.boot_completed"] = b"0"
    elif problem == "digest":
        invalid = tmp_path / "invalid"
        invalid.write_bytes(b"bad")
        monkeypatch.setattr(phone, "DISPLAY_DEX", invalid)
    elif problem == "power":
        replies["dumpsys", "power"] = b""
    elif problem == "late":
        proc.communicate.side_effect = phone.subprocess.TimeoutExpired("helper", 10)
    elif problem == "malformed":
        proc.stdout.read.side_effect = [b"A", b"?"]
    elif problem == "lost":
        proc.returncode = 1
    elif problem == "still_showing":
        proc.stdout.read.side_effect = [b"A", b"C", b"D"]
    elif problem in ("other_task", "other_page", "bad_length"):
        proc.communicate.return_value = (
            {
                "other_task": struct.pack(">Q", 17),
                "other_page": struct.pack(">Q", 14),
                "bad_length": b"short",
            }[problem],
            None,
        )
    if problem == "power":
        assert phone.dispatch(cmd) == {
            "woke": False,
            "cover_dismissed": False,
            "state": "check_display",
        }
    else:
        with pytest.raises(phone.Refused):
            phone.dispatch(cmd)
    assert launch.call_count == int(
        problem
        in (
            "late",
            "malformed",
            "lost",
            "still_showing",
            "other_task",
            "other_page",
            "no_dismissal_ack",
            "bad_length",
        )
    )
    assert released(launch).count(b"\x02") <= 1
    assert not inputs(phone)
    assert phone._display_deadline.get() is None


@pytest.mark.parametrize(
    "problem",
    [
        "occluded",
        "dreaming",
        "wrong_user",
        "ambiguous",
        "missing",
        "changed",
        "other_focus",
        "bounds",
        "uid",
        "app",
        "wrong_kind",
        "extra_above",
        "extra_below",
        "keyboard",
        "fake_bar",
        "wrong_taskbar",
        "changing_uid",
        "late_overlay",
        "after_wake",
    ],
)
def test_trusted_resume_never_releases_through_other_windows(
    device, monkeypatch, problem
):
    phone, replies, launch = trusted_helper(
        device, monkeypatch, b"SU" if problem == "after_wake" else b"ACD"
    )
    if problem == "occluded":
        replies[GUARD] = COVER_POLICY.replace(b"occluded=false", b"occluded=true")
    elif problem == "dreaming":
        replies[GUARD] = COVER_POLICY.replace(b"dreaming=false", b"dreaming=true")
    elif problem == "wrong_user":
        replies[GUARD] = COVER_POLICY.replace(b"currentUser=0", b"currentUser=10")
    elif problem == "ambiguous":
        replies[GUARD] += b"    occluded=false\n"
    elif problem == "missing":
        replies[GUARD] = b""
    elif problem in ("changed", "changing_uid"):
        original = phone.adb.side_effect

        def change(*cmd, **kwargs):
            if "com.android.systemui" in cmd:
                if problem == "changed":
                    replies[DISPLAYS] = COVER_FOCUS.replace(b"fabc", b"ffab")
                else:
                    replies[WINDOWS] = COVER_LAYER.replace(b"10378", b"10555")
            return original(*cmd, **kwargs)

        phone.adb.side_effect = change
    elif problem == "late_overlay":
        original = phone.adb.side_effect
        reads = 0

        def cover_change(*cmd, **kwargs):
            nonlocal reads
            if cmd[1:] == WINDOWS:
                reads += 1
                if reads == 3:
                    replies[WINDOWS] += window(
                        1, "private.app", kind="APPLICATION_OVERLAY"
                    )
            return original(*cmd, **kwargs)

        phone.adb.side_effect = cover_change
    elif problem == "other_focus":
        replies[DISPLAYS] = DISPLAY + FOCUS
    elif problem == "bounds":
        replies[WINDOWS] = COVER_LAYER.replace(b"[1200,2670]", b"[1000,2670]")
    elif problem == "uid":
        replies[WINDOWS] = COVER_LAYER.replace(b"10378", b"12345")
    elif problem == "app":
        replies[WINDOWS] = COVER_LAYER.replace(b"com.android.systemui", b"other.app")
    elif problem == "wrong_kind":
        replies[WINDOWS] = COVER_LAYER.replace(
            b"NOTIFICATION_SHADE", b"APPLICATION_OVERLAY"
        )
    elif problem == "extra_above":
        replies[WINDOWS] = window(0, "private.app") + COVER_LAYER.replace(
            b"#0 ", b"#1 "
        )
    elif problem == "fake_bar":
        replies[WINDOWS] += window(
            1,
            "com.android.systemui",
            "StatusBar",
            "[0,0][1200,96]",
            "APPLICATION_OVERLAY",
        )
    elif problem == "wrong_taskbar":
        replies[WINDOWS] += window(
            1, "private.app", "Taskbar", "[0,2550][1200,2670]", "NAVIGATION_BAR"
        )
    elif problem in ("extra_below", "keyboard"):
        replies[WINDOWS] += window(
            1,
            "private.app",
            kind="INPUT_METHOD" if problem == "keyboard" else "APPLICATION_OVERLAY",
        )
    assert phone.dispatch(["resume-trusted-yuu"]) == {
        "woke": problem == "after_wake",
        "cover_dismissed": False,
        "state": "check_display",
    }
    assert released(launch) == [b"\x01"]
    assert not any(c.args[1:] == NAV_UI for c in phone.adb.call_args_list)
    assert len(inputs(phone)) == int(problem == "after_wake")


@pytest.mark.parametrize("field", ["task", "activity"])
def test_playtime_immersive_standalone_binds_activity_and_task(device, field):
    phone, replies = play_page(device)
    play_edges(replies, play_edge())
    replies[WINDOWS] = play_edge() + play_layer(1, PLAY_ACTIVITY, b"beef")
    original = phone.adb.side_effect

    def replace(*args, **kwargs):
        if args[1:] == NAV_UI:
            if field == "activity":
                replies[WINDOWS] = replies[WINDOWS].replace(b"affe u0", b"babe u0")
            else:
                replies[WINDOWS] = play_edge() + play_layer(
                    1, PLAY_ACTIVITY, b"beef", task=32
                )
        return original(*args, **kwargs)

    phone.adb.side_effect = replace
    with pytest.raises(phone.Refused):
        phone.dispatch(["tap", 600, 2375])
    assert not inputs(phone)


@pytest.mark.parametrize("proof", [14, 17])
def test_trusted_resume_must_match_proof_before_hierarchy(device, monkeypatch, proof):
    phone, _replies, launch = trusted_helper(device, monkeypatch, b"AO")
    launch.return_value.communicate.return_value = (struct.pack(">Q", proof), None)
    original = phone.adb.side_effect

    def protected(*cmd, **kwargs):
        if cmd[1:] == NAV_UI:
            return xml(element("password", extra='password="true"'))
        return original(*cmd, **kwargs)

    phone.adb.side_effect = protected
    with pytest.raises(phone.Refused, match="Cannot verify trusted display"):
        phone.dispatch(["resume-trusted-yuu"])
    assert not any(c.args[1:] == NAV_UI for c in phone.adb.call_args_list)
    assert not inputs(phone)


@pytest.mark.parametrize("changed", [True, False])
def test_trusted_resume_masks_private_controller_diagnostics(
    device, monkeypatch, changed
):
    phone, replies, _launch = trusted_helper(device, monkeypatch, b"AO")
    original = phone.adb.side_effect

    def protected(*cmd, **kwargs):
        if cmd[1:] == NAV_UI:
            if changed:
                replies[WINDOWS] = play_layer(0, PLAY_ACTIVITY, b"beef", task=32)
            return xml(element("password", extra='password="true"'))
        return original(*cmd, **kwargs)

    phone.adb.side_effect = protected
    with pytest.raises(phone.Refused, match="Cannot verify trusted display"):
        phone.dispatch(["resume-trusted-yuu"])
    assert sum(c.args[1:] == NAV_UI for c in phone.adb.call_args_list) == 1
    assert not inputs(phone)


@pytest.mark.parametrize(
    "page,has_evidence",
    [
        (web_tabs(title=False), True),
        (web_tabs(title=False, help_tab=False), False),
        (rounded_tabs(title=False), True),
        (rounded_tabs(title=False, help_tab=False), False),
        (rounded_tabs().replace(b"[399,2250]", b"[397,2250]"), False),
    ],
)
def test_resume_verifies_webview_tabs_without_exposing_diagnostics(
    device, monkeypatch, page, has_evidence
):
    phone, _, _ = trusted_helper(device, monkeypatch, b"AO")
    original = phone.adb.side_effect

    def inspect(*cmd, **kwargs):
        if cmd[1:] == NAV_UI:
            return page
        return original(*cmd, **kwargs)

    phone.adb.side_effect = inspect
    if has_evidence:
        assert phone.dispatch(["resume-trusted-yuu"]) == {
            "woke": False,
            "state": "verified_yuu",
            "cover_dismissed": False,
        }
    else:
        with pytest.raises(phone.Refused, match="^Cannot verify trusted display[.]$"):
            phone.dispatch(["resume-trusted-yuu"])
    assert not inputs(phone) and phone._choice is None
