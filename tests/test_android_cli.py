"""Synthetic screens only. Never connect these tests to a phone."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

pytest.importorskip("mcp")
import android_cli as cli
import android_mcp as bridge

YUU = "com.yuurewards.app"
STATUS = {
    "private": False,
    "booted": True,
    "setup_required": False,
    "play_store": True,
    "yuu": True,
    "android_version": "16",
}
HEALTH = {
    "uptime_s": 450,
    "load_1m": 0.1,
    "display_asleep": False,
    "yuu_foreground": True,
    "yuu_anr_dialog": False,
}


def node(text, rid="", bounds="[20,50][80,110]", *, package=YUU, enabled=True):
    return {
        "text": text,
        "content-desc": "",
        "package": package,
        "bounds": bounds,
        "resource-id": rid,
        "clickable": "true",
        "enabled": "true" if enabled else "false",
    }


HOME = [
    node("主頁"),
    node("yuu 玩樂", YUU + ":id/serviceNameTextView", "[386,967][511,1004]"),
]
TABS = [
    node("Playtime", bounds="[0,0][720,1280]"),
    node("應用程式", "simple-tab-0", "[0,1140][240,1280]"),
    node("進行中", "simple-tab-1", "[240,1140][480,1280]"),
    node("幫助", "simple-tab-2", "[480,1140][720,1280]"),
]
EMPTY = TABS + [node("noCampaignsImage"), node("目前沒有符合您玩的遊戲。明天再來！")]
ACTIVE = TABS + [node("準備好賺取了嗎？"), node("打開目錄")]


@pytest.fixture
def phone(monkeypatch):
    state = {"status": STATUS, "health": HEALTH, "ui": HOME}

    def request(action, *args):
        answer = state.get(action, {"ok": True})
        if callable(answer):
            answer = answer()
        if isinstance(answer, Exception):
            raise answer
        return answer

    send = Mock(side_effect=request)
    monkeypatch.setattr(bridge, "command", send)
    return state, send


def run(capsys, *args, success=True):
    code = cli.main(["--json", *args])
    out, err = capsys.readouterr()
    assert not err
    result = json.loads(out)
    assert (code == 0) is success
    assert result["ok"] is success
    return result


def test_yuu_catalog_has_a_small_truthful_result(phone, capsys):
    state, send = phone
    state["ui"] = iter([HOME, HOME, EMPTY]).__next__
    assert run(capsys, "yuu", "games") == {
        "ok": True,
        "tab": "catalog",
        "state": "empty",
    }
    assert [c for c in send.call_args_list if c.args[0] == "tap"] == [
        call("tap", 448, 985)
    ]


def test_already_in_playtime_does_not_repeat_input(phone, capsys):
    state, send = phone
    state["ui"] = EMPTY
    assert run(capsys, "yuu", "games")["state"] == "empty"
    assert all(c.args[0] in ("ui", "status", "health") for c in send.call_args_list)


@pytest.mark.parametrize(
    "screen",
    [
        HOME + [HOME[1]],
        [node("yuu 玩樂", enabled=False)],
        [node("yuu 玩樂", package="other.app")],
        [node("yuu 玩樂", bounds="[0,0][0,0]")],
        [node("yuu 玩樂", bounds="[15,40][721,1200]")],
        HOME + [node("Other", bounds="[0,0][1080,1920]")],
        HOME + [node("驗證碼")],
    ],
)
def test_uncertain_tap_refused(phone, capsys, screen):
    state, send = phone
    state["ui"] = screen
    run(capsys, "tap", "--text", "yuu 玩樂", success=False)
    assert all(c.args[0] in ("ui", "status", "health") for c in send.call_args_list)


def test_a_lost_reply_never_replays_a_tap(phone, capsys):
    state, send = phone
    state["tap"] = bridge.ToolError("private diagnostic detail")
    result = run(capsys, "tap", "--text", "yuu 玩樂", success=False)
    assert result["effect"] == "unknown"
    assert "private diagnostic" not in str(result)
    assert send.call_args_list.count(call("tap", 448, 985)) == 1


def test_invalid_acknowledgment_is_an_unknown_outcome(phone, capsys):
    state, send = phone
    state["tap"] = {"ok": 1}
    result = run(capsys, "tap", "--text", "yuu 玩樂", success=False)
    assert result == {"ok": False, "error": "check_before_retry", "effect": "unknown"}
    assert send.call_args_list.count(call("tap", 448, 985)) == 1


@pytest.mark.parametrize("focus", ["unknown", "com.android.launcher3", YUU])
def test_catalog_from_launcher_waits_for_webview_without_relaunch(
    phone, capsys, monkeypatch, focus
):
    state, send = phone
    monkeypatch.setattr("android_ui.time.sleep", lambda _: None)
    launcher = {**HEALTH, "yuu_foreground": False}
    state["health"] = iter([launcher, launcher, HEALTH]).__next__
    state["yuu"] = {"requested": "yuu", "foreground": focus}
    state["ui"] = iter([[node("Splash")], HOME, HOME, TABS[:1], EMPTY]).__next__
    assert run(capsys, "yuu", "games")["state"] == "empty"
    assert send.call_args_list[:6] == [
        call("status"),
        call("health"),
        call("yuu"),
        call("health"),
        call("health"),
        call("ui"),
    ]
    assert send.call_args_list.count(call("yuu")) == 1
    assert send.call_args_list.count(call("tap", 448, 985)) == 1


def test_launch_acknowledgment_rejects_malformed_package(phone, capsys):
    state, send = phone
    state["health"] = {**HEALTH, "yuu_foreground": False}
    state["yuu"] = {"requested": "yuu", "foreground": "bad/Activity"}
    result = run(capsys, "yuu", "open", success=False)
    assert result == {"ok": False, "error": "launch_unverified", "effect": "unknown"}
    assert send.call_args_list == [call("status"), call("health"), call("yuu")]


def test_slow_launch_health_consumes_wait_budget(phone, capsys, monkeypatch):
    state, send = phone
    clock = Mock()
    clock.monotonic.return_value = 10
    monkeypatch.setattr("android_ui.time", clock)

    def health():
        if call("yuu") not in send.call_args_list:
            return {**HEALTH, "yuu_foreground": False}
        clock.monotonic.return_value = 12
        return HEALTH

    state["health"] = health
    state["yuu"] = {"requested": "yuu", "foreground": YUU}
    result = run(capsys, "--timeout", "1", "yuu", "open", success=False)
    assert result == {"ok": False, "error": "timeout", "effect": "acknowledged"}
    assert send.call_args_list == [
        call("status"),
        call("health"),
        call("yuu"),
        call("health"),
    ]


def test_zero_budget_one_immediate_launch_observation(phone, capsys):
    state, send = phone
    state["health"] = iter([{**HEALTH, "yuu_foreground": False}, HEALTH]).__next__
    state["yuu"] = {"requested": "yuu", "foreground": "unknown"}
    assert run(capsys, "--timeout", "0", "yuu", "open")["app"] == YUU
    assert send.call_args_list == [
        call("status"),
        call("health"),
        call("yuu"),
        call("health"),
        call("ui"),
    ]


@pytest.mark.parametrize(
    ("after", "error"),
    [
        ({**HEALTH, "yuu_foreground": False}, "timeout"),
        ({**HEALTH, "yuu_anr_dialog": True}, "not_responding"),
        (bridge.ToolError("Private mode. Operator in control."), "private"),
    ],
)
def test_unconfirmed_foreground_after_launch_never_reads_another_app(
    phone, capsys, after, error
):
    state, send = phone
    state["health"] = iter([{**HEALTH, "yuu_foreground": False}, after]).__next__
    state["yuu"] = {"requested": "yuu", "foreground": "unknown"}
    result = run(capsys, "--timeout", "0", "yuu", "open", success=False)
    assert result == {"ok": False, "error": error, "effect": "acknowledged"}
    assert send.call_args_list == [
        call("status"),
        call("health"),
        call("yuu"),
        call("health"),
    ]


def test_switch_to_active_and_leave_empty_tab_alone(phone, capsys):
    state, send = phone
    state["ui"] = iter([EMPTY, EMPTY, ACTIVE, ACTIVE]).__next__
    for _ in range(2):
        assert run(capsys, "yuu", "games", "--active") == {
            "ok": True,
            "tab": "active",
            "state": "empty",
        }
    assert send.call_args_list.count(call("tap", 360, 1210)) == 1


def test_cards_are_never_selected_or_inferred_from_just_the_tabs(phone, capsys):
    state, send = phone
    state["ui"] = iter([ACTIVE, ACTIVE, TABS + [node("New card")]]).__next__
    assert run(capsys, "yuu", "games") == {
        "ok": True,
        "state": "inspect",
        "requested_tab": "catalog",
        "tab_verified": False,
    }
    assert [c for c in send.call_args_list if c.args[0] == "tap"] == [
        call("tap", 120, 1210)
    ]
    state["ui"] = TABS[:1]
    assert (
        run(capsys, "--timeout", "0", "yuu", "games", success=False)["error"]
        == "timeout"
    )
    state["ui"] = TABS + ACTIVE[4:] + EMPTY[4:]
    assert run(capsys, "yuu", "games", success=False)["error"] == "unverified_playtime"
    state["ui"] = [node("Some other view")]
    assert run(capsys, "yuu", "games", success=False)["error"] == "need_yuu_home"


def test_close_description_is_not_loaded_content(phone, capsys, monkeypatch):
    state, send = phone
    monkeypatch.setattr("android_ui.time.sleep", lambda _: None)
    loading = TABS + [node("") | {"content-desc": "關閉"}]
    state["ui"] = iter([ACTIVE, ACTIVE, loading, EMPTY]).__next__
    assert run(capsys, "yuu", "games") == {
        "ok": True,
        "tab": "catalog",
        "state": "empty",
    }
    assert send.call_args_list.count(call("tap", 120, 1210)) == 1


@pytest.mark.parametrize(
    ("key", "value", "error"),
    [
        ("status", {"private": True}, "private"),
        ("status", {**STATUS, "setup_required": True}, "not_ready"),
        ("status", {**STATUS, "booted": False}, "not_ready"),
        ("status", {**STATUS, "play_store": False}, "not_ready"),
        ("status", {**STATUS, "yuu": False}, "not_installed"),
        ("status", {}, "invalid_reply"),
        ("health", {**HEALTH, "yuu_anr_dialog": True}, "not_responding"),
        ("health", {**HEALTH, "yuu_anr_dialog": None}, "check_foreground"),
        ("health", {**HEALTH, "display_asleep": True}, "check_display"),
        ("health", {**HEALTH, "yuu_foreground": None}, "check_foreground"),
        (
            "health",
            {**HEALTH, "yuu_foreground": False, "uptime_s": 50, "load_1m": 8},
            "boot_busy",
        ),
        ("health", {**HEALTH, "yuu_foreground": False, "load_1m": None}, "boot_busy"),
        ("health", {**HEALTH, "load_1m": "private diagnostic"}, "invalid_reply"),
        (
            "ui",
            bridge.ToolError("Private mode. Only the operator can resume control."),
            "private",
        ),
        ("ui", bridge.ToolError("Sign-in window. Use private mode."), "private_screen"),
        (
            "ui",
            bridge.ToolError("Password field visible. Use private mode."),
            "private_screen",
        ),
        ("ui", bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
    ],
)
def test_blockers_prevent_writes(phone, capsys, key, value, error):
    state, send = phone
    state[key] = value
    assert run(capsys, "yuu", "games", success=False) == {"ok": False, "error": error}
    assert all(c.args[0] in ("ui", "health", "status") for c in send.call_args_list)


def test_snapshot_and_diagnostics_never_dump_raw_fields(phone, capsys):
    state, send = phone
    state["ui"] = [
        node("private text", YUU + ":id/titleView")
        | {"content-desc": "https://example.test/secret"},
        node("private text", "private_id"),
        node("關閉", bounds="[0,0][0,0]"),
    ]
    result = run(capsys, "snapshot")
    assert result["elements"][0]["id"] == YUU + ":id/titleView"
    assert len(result["elements"]) == 2 and all(
        "text" not in n for n in result["elements"]
    )
    assert "private" not in str(result) and "secret" not in str(result)
    state["health"] = {**HEALTH, "unexpected": "private diagnostic"}
    assert "unexpected" not in run(capsys, "health")
    state["status"] = {"private": True, "unexpected": "private diagnostic"}
    send.reset_mock()
    assert run(capsys, "status") == {"ok": True, "private": True}
    send.assert_called_once_with("status")


def test_target_is_rechecked_before_writing(phone, capsys):
    state, send = phone
    state["ui"] = iter(
        [HOME, [HOME[0], {**HOME[1], "bounds": "[20,30][90,180]"}]]
    ).__next__
    assert (
        run(capsys, "tap", "--text", "yuu 玩樂", success=False)["error"]
        == "changed_target"
    )
    state["ui"] = iter(
        [HOME, bridge.ToolError("Private mode. Use the operator.")]
    ).__next__
    assert run(capsys, "tap", "--text", "yuu 玩樂", success=False)["error"] == "private"
    state["ui"] = [node("Go")] + [node("Other")] * 149
    assert run(capsys, "tap", "--text", "Go", success=False)["error"] == "truncated_ui"
    assert all(c.args[0] != "tap" for c in send.call_args_list)


def test_matches_exact_text_description_and_full_resource_id(phone, capsys):
    state, send = phone
    state["ui"] = [
        node("Next"),
        node("", YUU + ":id/next", bounds="[40,80][120,160]")
        | {"content-desc": "Next"},
    ]
    result = run(capsys, "tap", "--text", "Next", "--id", YUU + ":id/next", "--dry-run")
    assert result["target"]["bounds"] == [40, 80, 120, 160]
    assert not any(c.args[0] == "tap" for c in send.call_args_list)
    assert run(capsys, "wait", "--text", "Next")["matches"] == 2
    run(capsys, "tap", "--text", "Nex", success=False)
    state["ui"] = iter([HOME, HOME, TABS[:1]]).__next__
    assert run(capsys, "tap", "--text", "yuu 玩樂", "--expect", "Playtime")["verified"]


def test_postcondition_timeout_reports_acknowledged_tap(phone, capsys):
    _, send = phone
    result = run(
        capsys,
        "--timeout",
        "0",
        "tap",
        "--text",
        "yuu 玩樂",
        "--expect",
        "Playtime",
        success=False,
    )
    assert result == {"ok": False, "error": "timeout", "effect": "acknowledged"}
    assert send.call_args_list.count(call("tap", 448, 985)) == 1


@pytest.mark.parametrize("already", [True, False])
def test_tap_refuses_preexisting_postcondition(phone, capsys, already):
    state, send = phone
    both = HOME + [node("Next")]
    state["ui"] = iter([both if already else HOME, both]).__next__
    result = run(capsys, "tap", "--text", "yuu 玩樂", "--expect", "Next", success=False)
    assert result == {"ok": False, "error": "already_visible"}
    assert all(c.args[0] != "tap" for c in send.call_args_list)


@pytest.mark.parametrize(
    "args",
    [
        ["tap"],
        ["tap", "--text", "123456"],
        ["tap", "--id", "account_password"],
        ["tap", "--text", "https://example.test/data"],
        ["key", "enter"],
        ["adb", "shell"],
        ["--app", "com.android.vending", "snapshot"],
        ["--app", "other.app", "yuu", "games"],
        ["--app", "my.app;echo", "snapshot"],
        ["--timeout", "65", "wait", "--text", "Next"],
        ["type", "private-data"],
        ["--no-check", "tap", "--text", "bad"],
    ],
)
def test_rejects_bad_options_before_access(phone, capsys, args):
    _, send = phone
    assert "private-data" not in str(run(capsys, *args, success=False))
    send.assert_not_called()


def test_other_app_guard_and_wake(phone, capsys):
    state, send = phone
    state["health"] = {**HEALTH, "yuu_foreground": False}
    state["ui"] = [node("Next", package="org.example")]
    assert run(capsys, "--app", "org.example", "swipe", "up")["swiped"] == "up"
    assert call("swipe", 360, 990, 360, 350, 500) in send.call_args_list
    assert run(capsys, "--app", "org.example", "key", "back")["key"] == "back"
    assert run(capsys, "key", "wake", success=False)["error"] == "sleep_unconfirmed"
    send.reset_mock()
    state["health"] = {**HEALTH, "display_asleep": True, "yuu_anr_dialog": None}
    assert run(capsys, "key", "wake")["key"] == "wake"
    assert send.call_args_list == [call("status"), call("health"), call("wake")]


def test_interactive_mode_reuses_options_and_never_invokes_a_shell(
    phone, capsys, monkeypatch
):
    state, send = phone
    state["ui"] = [node("Next", package="org.example")]
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    lines = iter(["wait --text Next", "!echo private-data", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert cli.main(["--app", "org.example", "--json", "repl"]) == 0
    assert [
        json.loads(line)["ok"] for line in capsys.readouterr().out.splitlines()
    ] == [True, False]
    assert len(send.call_args_list) == 3
    monkeypatch.setattr("builtins.input", lambda _: "exit")
    assert cli.main([]) == 0


def test_concurrent_click_refused(phone, capsys):
    _, send = phone
    with Path(cli.__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run(capsys, "key", "home", success=False)["error"] == "cli_busy"
    send.assert_not_called()


def test_repl_options_alone_do_not_start_a_nested_prompt(phone, capsys, monkeypatch):
    _, send = phone
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    lines = iter(["--timeout 1", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert cli.main([]) == 0
    assert "Usage:" in capsys.readouterr().out
    send.assert_not_called()


def test_repl_accepts_command_names_as_values_and_rejects_recursion(
    phone, capsys, monkeypatch
):
    state, send = phone
    state["ui"] = [node("repl")]
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    lines = iter(["wait --text repl", "--timeout 1 repl", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(lines))
    assert cli.main(["--json", "repl"]) == 0
    assert [json.loads(s) for s in capsys.readouterr().out.splitlines()] == [
        {"ok": True, "matches": 1, "truncated": False},
        {"ok": False, "error": "nested_repl"},
    ]
    assert send.call_args_list == [call("status"), call("health"), call("ui")]


def test_json_repl_separates_prompts_and_redacts_parse_errors(
    phone, capsys, monkeypatch
):
    _, send = phone
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    lines = iter(["wait --text 'unclosed", "exit"])

    def terminal(prompt):
        sys.stdout.write(prompt)
        return next(lines)

    monkeypatch.setattr("builtins.input", terminal)
    assert cli.main(["--json", "repl"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == {"ok": False, "error": "usage"}
    assert output.err == "android> android> "
    send.assert_not_called()


def test_installed_entry_point_does_not_import_from_cwd(tmp_path):
    root = Path(cli.__file__).parent
    install = tmp_path / ".local/share/t3-android"
    (install / "venv/bin").mkdir(parents=True)
    (install / "venv/bin/python").symlink_to(sys.executable)
    for name in ("android_cli.py", "android_ui.py", "cli-anything-android"):
        shutil.copy(root / name, install / name)
    (install / "android_mcp.py").write_text(
        "def command(action):\n assert action=='status'\n return {'private':True}\n"
    )
    (tmp_path / "android_mcp.py").write_text("raise AssertionError('unsafe import')\n")
    entry = tmp_path / "cli-anything-android"
    entry.symlink_to(install / entry.name)
    proc = subprocess.run(
        [entry, "--json", "status"],
        cwd=tmp_path,
        env={**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        timeout=10,
        check=True,
    )
    assert not proc.stderr and json.loads(proc.stdout) == {"ok": True, "private": True}
