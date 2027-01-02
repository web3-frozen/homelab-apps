"""Synthetic one-frame game controller tests. Never connect to a phone."""

import base64
import fcntl
import json
import stat
import struct
import zlib
from pathlib import Path
from unittest.mock import Mock, call

import pytest

pytest.importorskip("mcp")
import android_cli as cli
import android_mcp as bridge
import android_ui

PACKAGE = "com.example.game"
FRAME = "0123456789abcdef01234567"
READY = {
    "state": "ready",
    "package": PACKAGE,
    "width": 600,
    "height": 1335,
}
LEGACY_STATUS = {
    "private": False,
    "booted": True,
    "setup_required": False,
    "play_store": True,
    "yuu": True,
    "android_version": "16",
}


def chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def make_png(width=600, height=1335, trailer=b""):
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
        + trailer
    )


def screen_reply(
    width=600,
    height=1335,
    *,
    image=None,
    package=PACKAGE,
    frame=FRAME,
):
    image = make_png(width, height) if image is None else image
    return {
        "package": package,
        "width": width,
        "height": height,
        "frame": frame,
        "png": base64.b64encode(image).decode("ascii"),
    }


@pytest.fixture
def phone(monkeypatch):
    state = {
        "status": LEGACY_STATUS,
        "game-status": dict(READY),
        "game-screen": screen_reply(),
        "game-tap": {"ok": True},
        "game-swipe": {"ok": True},
        "game-back": {"ok": True},
        "game-activity": {"ok": True},
    }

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


def test_capture_refusals_are_fixed_and_leave_no_file(
    phone, capsys, tmp_path, monkeypatch
):
    state, send = phone
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "workloads/android")
    )
    import seeker_play

    assert android_ui.CAPTURE_CHECKS == seeker_play.CAPTURE_CHECKS
    path = tmp_path / "frame.png"
    for check in android_ui.CAPTURE_CHECKS:
        state["game-screen"] = bridge.ToolError("Game capture failed. " + check)
        assert run(
            capsys, "game", "screenshot", "--output", str(path), success=False
        ) == {
            "ok": False,
            "error": "game_frame_unavailable",
            "check": check,
        }
        assert not path.exists()
    assert send.call_args_list == [
        call("game-status"),
        call("game-screen", PACKAGE),
    ] * len(android_ui.CAPTURE_CHECKS)
    for code in (
        "controls_policy extra",
        "ready",
        "foreign.package",
        "input_timeout\n",
    ):
        state["game-screen"] = bridge.ToolError("Game capture failed. " + code)
        assert run(
            capsys, "game", "screenshot", "--output", str(path), success=False
        ) == {
            "ok": False,
            "error": "bridge_unavailable",
        }
        assert not path.exists()


def test_diagnose_returns_a_code_only_and_rejects_app_override(
    phone, capsys, monkeypatch
):
    state, send = phone
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "workloads/android")
    )
    import seeker_play

    assert android_ui.GAME_CHECKS == seeker_play.CHECKS
    for check in android_ui.GAME_CHECKS:
        state["game-diagnose"] = {"check": check}
        assert run(capsys, "game", "diagnose") == {"ok": True, "check": check}
    assert send.call_args_list == [call("game-diagnose")] * len(android_ui.GAME_CHECKS)
    send.reset_mock()
    run(capsys, "--app", PACKAGE, "game", "diagnose", success=False)
    run(capsys, "game", "diagnose", "game-screen", success=False)
    send.assert_not_called()


@pytest.mark.parametrize(
    "reply",
    [
        None,
        READY,
        {"check": []},
        {"check": PACKAGE},
        {"check": "ready", "package": PACKAGE},
    ],
)
def test_diagnose_rejects_unexpected_data(phone, capsys, reply):
    state, _send = phone
    state["game-diagnose"] = reply
    assert run(capsys, "game", "diagnose", success=False) == {
        "ok": False,
        "error": "invalid_reply",
    }


@pytest.mark.parametrize("width,height", [(600, 1335), (1335, 600)])
def test_game_status_ready_and_refusals(phone, capsys, width, height):
    state, send = phone
    state["game-status"] = {**READY, "width": width, "height": height}
    assert run(capsys, "game", "status") == {
        "ok": True,
        "state": "ready",
        "package": PACKAGE,
        "width": width,
        "height": height,
    }
    assert send.call_args_list == [call("game-status")]
    for refusal in (
        "asleep",
        "locked",
        "not_game",
        "obstructed",
        "sensitive",
        "unavailable",
        "unsupported",
    ):
        send.reset_mock()
        state["game-status"] = {"state": refusal}
        assert run(capsys, "game", "status") == {"ok": True, "state": refusal}
        assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize(
    "reply,error",
    [
        (bridge.ToolError("Private mode. Operator in control."), "private"),
        (bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
        (None, "invalid_reply"),
        ({"state": "ready"}, "invalid_reply"),
        ({**READY, "extra": "private diagnostic"}, "invalid_reply"),
        ({"state": "locked", "extra": "private diagnostic"}, "invalid_reply"),
        ({"state": "unknown"}, "invalid_reply"),
        ({**READY, "width": 601}, "invalid_reply"),
        ({**READY, "width": True}, "invalid_reply"),
        ({**READY, "package": "bad package"}, "invalid_reply"),
        ({**READY, "package": "com.android.vending"}, "invalid_reply"),
        ({**READY, "package": "com.yuurewards.app"}, "invalid_reply"),
        ({**READY, "package": "com..example"}, "invalid_reply"),
        ({**READY, "package": "x." + "a" * 159}, "invalid_reply"),
    ],
)
def test_game_status_rejects_untrusted_or_broken_replies(phone, capsys, reply, error):
    state, send = phone
    state["game-status"] = reply
    result = run(capsys, "game", "status", success=False)
    assert result == {"ok": False, "error": error}
    assert "diagnostic" not in json.dumps(result)
    assert "private diagnostic" not in json.dumps(result)
    assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize("width,height", [(600, 1335), (1335, 600)])
def test_game_screenshot_writes_new_private_file_without_image_output(
    phone, capsys, tmp_path, width, height
):
    state, send = phone
    image = make_png(width, height)
    state["game-status"] = {**READY, "width": width, "height": height}
    state["game-screen"] = screen_reply(width, height, image=image)
    output = tmp_path / "frame.png"
    code = cli.main(["--json", "game", "screenshot", "--output", str(output)])
    out, err = capsys.readouterr()
    assert code == 0 and not err
    assert base64.b64encode(image).decode("ascii") not in out
    assert json.loads(out) == {
        "ok": True,
        "package": PACKAGE,
        "frame": FRAME,
        "width": width,
        "height": height,
        "filename": "frame.png",
    }
    assert output.read_bytes() == image
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert send.call_args_list == [
        call("game-status"),
        call("game-screen", PACKAGE),
    ]


@pytest.mark.parametrize(
    "refusal",
    [
        "asleep",
        "locked",
        "not_game",
        "obstructed",
        "sensitive",
        "unavailable",
        "unsupported",
    ],
)
def test_game_screenshot_requires_ready_status(phone, capsys, tmp_path, refusal):
    state, send = phone
    state["game-status"] = {"state": refusal}
    output = tmp_path / "frame.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(output),
        success=False,
    )
    assert result == {"ok": False, "error": refusal}
    assert not output.exists()
    assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda reply: reply | {"png": base64.b64encode(b"not a png").decode("ascii")},
        lambda reply: (
            reply | {"png": base64.b64encode(make_png(601, 1335)).decode("ascii")}
        ),
        lambda reply: (
            reply | {"png": base64.b64encode(make_png(600, 1335)[:-12]).decode("ascii")}
        ),
        lambda reply: (
            reply
            | {
                "png": base64.b64encode(make_png(600, 1335, trailer=b"tail")).decode(
                    "ascii"
                )
            }
        ),
        lambda reply: reply | {"png": "not-base64!"},
        lambda reply: reply | {"png": ""},
        lambda reply: reply | {"png": 123},
        lambda reply: {k: v for k, v in reply.items() if k != "png"},
        lambda reply: reply | {"package": "other.game"},
        lambda reply: reply | {"width": 601},
        lambda reply: reply | {"frame": FRAME.upper()},
        lambda reply: reply | {"frame": FRAME[:-1]},
        lambda reply: reply | {"extra": "private diagnostic"},
    ],
)
def test_game_screenshot_rejects_malformed_or_extra_data(
    phone, capsys, tmp_path, mutation
):
    state, send = phone
    state["game-screen"] = mutation(screen_reply())
    output = tmp_path / "frame.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(output),
        success=False,
    )
    assert result == {"ok": False, "error": "invalid_reply"}
    assert "diagnostic" not in json.dumps(result)
    assert not output.exists()
    assert send.call_args_list == [
        call("game-status"),
        call("game-screen", PACKAGE),
    ]


@pytest.mark.parametrize(
    "reply,error",
    [
        (bridge.ToolError("Private mode. Operator in control."), "private"),
        (bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
    ],
)
def test_game_screenshot_rpc_errors_are_fixed_and_create_nothing(
    phone, capsys, tmp_path, reply, error
):
    state, send = phone
    state["game-screen"] = reply
    output = tmp_path / "frame.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(output),
        success=False,
    )
    assert result == {"ok": False, "error": error}
    assert "diagnostic" not in json.dumps(result)
    assert not output.exists()
    assert send.call_args_list == [
        call("game-status"),
        call("game-screen", PACKAGE),
    ]


def test_game_screenshot_rejects_oversized_png(phone, capsys, tmp_path):
    state, _ = phone
    encoded = base64.b64encode(b"\x00" * 3_500_001).decode("ascii")
    state["game-screen"] = screen_reply() | {"png": encoded}
    output = tmp_path / "frame.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(output),
        success=False,
    )
    assert result == {"ok": False, "error": "invalid_reply"}
    assert not output.exists()


def test_game_screenshot_never_overwrites_or_follows_links(phone, capsys, tmp_path):
    _, send = phone
    existing = tmp_path / "exists.png"
    existing.write_bytes(b"keep me")
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(existing),
        success=False,
    )
    assert result == {"ok": False, "error": "output_exists"}
    assert existing.read_bytes() == b"keep me"
    send.assert_not_called()

    target = tmp_path / "target.png"
    target.write_bytes(b"untouched")
    link = tmp_path / "link.png"
    link.symlink_to(target)
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(link),
        success=False,
    )
    assert result["ok"] is False
    assert target.read_bytes() == b"untouched"
    assert link.is_symlink()
    send.assert_not_called()

    real = tmp_path / "real"
    real.mkdir()
    parent_link = tmp_path / "linked-parent"
    parent_link.symlink_to(real)
    linked_output = parent_link / "new.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(linked_output),
        success=False,
    )
    assert result == {"ok": False, "error": "invalid_output"}
    assert not (real / "new.png").exists()
    send.assert_not_called()

    missing = tmp_path / "missing-dir" / "new.png"
    result = run(
        capsys,
        "game",
        "screenshot",
        "--output",
        str(missing),
        success=False,
    )
    assert result == {"ok": False, "error": "invalid_output"}
    send.assert_not_called()


def test_game_tap_is_exactly_one_call_without_reads(phone, capsys):
    _, send = phone
    assert run(capsys, "game", "tap", "--frame", FRAME, "12", "34") == {"ok": True}
    assert send.call_args_list == [call("game-tap", FRAME, 12, 34)]


def test_game_back_is_exactly_one_call_without_reads(phone, capsys):
    _, send = phone
    assert run(capsys, "game", "back", "--frame", FRAME) == {"ok": True}
    assert send.call_args_list == [call("game-back", FRAME)]


@pytest.mark.parametrize("duration", [None, "80", "1000"])
def test_game_swipe_is_exactly_one_call_without_reads(phone, capsys, duration):
    _, send = phone
    args = ["game", "swipe", "--frame", FRAME, "1", "2", "3", "4"]
    if duration is not None:
        args.extend(["--duration-ms", duration])
    assert run(capsys, *args) == {"ok": True}
    expected = 350 if duration is None else int(duration)
    assert send.call_args_list == [call("game-swipe", FRAME, 1, 2, 3, 4, expected)]


@pytest.mark.parametrize(
    "args",
    [
        ["game", "tap", "--frame", FRAME.upper(), "1", "2"],
        ["game", "tap", "--frame", FRAME[:-1], "1", "2"],
        ["game", "tap", "--frame", FRAME + "0", "1", "2"],
        ["game", "tap", "--frame", "z" * 24, "1", "2"],
        ["game", "tap", "--frame", FRAME, "-1", "2"],
        ["game", "tap", "--frame", FRAME, "1", "-2"],
        ["game", "tap", "--frame", FRAME, "1"],
        ["game", "swipe", "--frame", FRAME.upper(), "1", "2", "3", "4"],
        ["game", "swipe", "--frame", FRAME, "1", "2", "3", "4", "--duration-ms", "79"],
        [
            "game",
            "swipe",
            "--frame",
            FRAME,
            "1",
            "2",
            "3",
            "4",
            "--duration-ms",
            "1001",
        ],
        ["game", "swipe", "--frame", FRAME, "-1", "2", "3", "4"],
        ["game", "keep-awake", "--seconds", "0"],
        ["game", "keep-awake", "--seconds", "601"],
        ["game", "screenshot"],
    ],
)
def test_game_bad_arguments_fail_before_bridge(phone, capsys, args):
    _, send = phone
    result = run(capsys, *args, success=False)
    assert result["ok"] is False
    send.assert_not_called()


@pytest.mark.parametrize(
    "action,args",
    [
        ("game-tap", ["game", "tap", "--frame", FRAME, "10", "20"]),
        (
            "game-swipe",
            ["game", "swipe", "--frame", FRAME, "1", "2", "3", "4"],
        ),
        (
            "game-activity",
            ["game", "keep-awake", "--seconds", "600"],
        ),
    ],
)
@pytest.mark.parametrize(
    "reply",
    [
        bridge.ToolError("private diagnostic detail"),
        {"ok": 1},
        {"ok": True, "extra": "private diagnostic"},
        None,
    ],
)
def test_game_side_effects_never_retry_on_lost_or_bad_reply(
    phone, capsys, monkeypatch, action, args, reply
):
    state, send = phone
    if action == "game-activity":
        from android_ui import time as ui_time

        monkeypatch.setattr(ui_time, "sleep", lambda _: None)
        monkeypatch.setattr(ui_time, "time_ns", lambda: 1_000_000_000)
    state[action] = reply
    result = run(capsys, *args, success=False)
    assert result == {
        "ok": False,
        "error": "check_before_retry",
        "effect": "unknown",
    }
    assert "diagnostic" not in json.dumps(result)
    expected = [call("game-status")] if action == "game-activity" else []
    expected.append(
        call(
            action,
            PACKAGE if action == "game-activity" else FRAME,
            *(
                [601000]
                if action == "game-activity"
                else ((10, 20) if action == "game-tap" else (1, 2, 3, 4, 350))
            ),
        )
    )
    assert send.call_args_list == expected


def test_game_keep_awake_signals_every_fifteen_seconds_without_cli_lock(
    phone, capsys, monkeypatch
):
    _, send = phone
    tick = [0.0]
    delays = []

    def advance(delay):
        delays.append(delay)
        tick[0] += delay

    from android_ui import time as ui_time

    monkeypatch.setattr(ui_time, "monotonic", lambda: tick[0])
    monkeypatch.setattr(ui_time, "time_ns", lambda: int((tick[0] + 1) * 1_000_000_000))
    monkeypatch.setattr(ui_time, "sleep", advance)
    with Path(cli.__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = run(capsys, "game", "keep-awake", "--seconds", "31")
    assert result == {"ok": True, "signals": 3}
    assert tick[0] == 31
    assert delays == [15, 15, 1]
    assert send.call_args_list == [
        call("game-status"),
        call("game-activity", PACKAGE, 32000),
        call("game-activity", PACKAGE, 32000),
        call("game-activity", PACKAGE, 32000),
    ]


def test_game_keep_awake_refuses_nonready_game_without_activity(phone, capsys):
    state, send = phone
    state["game-status"] = {"state": "obstructed"}
    assert run(capsys, "game", "keep-awake", "--seconds", "1", success=False) == {
        "ok": False,
        "error": "obstructed",
    }
    assert send.call_args_list == [call("game-status")]


def test_game_tap_still_uses_device_gesture_lock(phone, capsys):
    _, send = phone
    with Path(cli.__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = run(
            capsys,
            "game",
            "tap",
            "--frame",
            FRAME,
            "1",
            "2",
            success=False,
        )
    assert result == {"ok": False, "error": "cli_busy"}
    send.assert_not_called()


def test_game_rejects_general_app_and_keeps_legacy_commands(phone, capsys):
    _, send = phone
    assert run(capsys, "status") == {"ok": True, **LEGACY_STATUS}
    assert send.call_args_list == [call("status")]
    for app in (PACKAGE, "com.yuurewards.app"):
        send.reset_mock()
        result = run(capsys, "--app", app, "game", "status", success=False)
        assert result == {"ok": False, "error": "wrong_app"}
        send.assert_not_called()
    assert {
        "status",
        "health",
        "wait",
        "tap",
        "swipe",
        "key",
        "keep-awake",
        "yuu",
        "game",
        "repl",
    }.issubset(cli.cli.commands)


def test_game_preflight_success_reads_only_status_and_preflight(phone, capsys):
    state, send = phone
    state["game-preflight"] = {"check": "controls_clear"}
    result = run(capsys, "game", "preflight")
    assert result == {"ok": True, "check": "controls_clear"}
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", PACKAGE),
    ]


@pytest.mark.parametrize(
    "check",
    [
        "controls_embedded",
        "controls_policy",
        "controls_limit",
        "task_isolation",
        "changing",
        "unavailable",
        "obstructed",
    ],
)
def test_game_preflight_denials_are_fixed_and_create_no_effect(phone, capsys, check):
    state, send = phone
    state["game-preflight"] = {"check": check}
    result = run(capsys, "game", "preflight", success=False)
    assert result == {
        "ok": False,
        "error": "game_preflight_blocked",
        "check": check,
    }
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", PACKAGE),
    ]


def test_game_preflight_rejects_extra_arguments_and_app_override(phone, capsys):
    _, send = phone
    for args in (
        ["game", "preflight", "extra"],
        ["game", "preflight", "--frame", FRAME],
        ["game", "preflight", "--output", "frame.png"],
    ):
        result = run(capsys, *args, success=False)
        assert result["ok"] is False
    result = run(capsys, "--app", PACKAGE, "game", "preflight", success=False)
    assert result == {"ok": False, "error": "wrong_app"}
    send.assert_not_called()


@pytest.mark.parametrize(
    "reply",
    [
        None,
        [],
        {},
        {"check": []},
        {"check": True},
        {"check": None},
        {"check": "ready"},
        {"check": "controls_clear "},
        {"check": "controls_policy extra"},
        {"check": "input_permission"},
        {"check": "controls_clear", "package": PACKAGE},
        {"check": "controls_policy", "extra": "private diagnostic"},
        {"state": "ready"},
    ],
)
def test_game_preflight_rejects_malformed_or_unknown_replies(phone, capsys, reply):
    state, send = phone
    state["game-preflight"] = reply
    result = run(capsys, "game", "preflight", success=False)
    assert result == {"ok": False, "error": "invalid_reply"}
    assert "diagnostic" not in json.dumps(result)
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", PACKAGE),
    ]


@pytest.mark.parametrize(
    "state_name",
    [
        "asleep",
        "locked",
        "not_game",
        "obstructed",
        "sensitive",
        "unavailable",
        "unsupported",
    ],
)
def test_game_preflight_requires_ready_status(phone, capsys, state_name):
    state, send = phone
    state["game-status"] = {"state": state_name}
    result = run(capsys, "game", "preflight", success=False)
    assert result == {"ok": False, "error": state_name}
    assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize(
    "action,reply,error",
    [
        (
            "game-status",
            bridge.ToolError("Private mode. Operator in control."),
            "private",
        ),
        (
            "game-status",
            bridge.ToolError("private diagnostic detail"),
            "bridge_unavailable",
        ),
        (
            "game-preflight",
            bridge.ToolError("Private mode. Operator in control."),
            "private",
        ),
        (
            "game-preflight",
            bridge.ToolError("private diagnostic detail"),
            "bridge_unavailable",
        ),
    ],
)
def test_game_preflight_private_and_lost_rpc_never_retry(
    phone, capsys, action, reply, error
):
    state, send = phone
    state[action] = reply
    result = run(capsys, "game", "preflight", success=False)
    assert result == {"ok": False, "error": error}
    assert "diagnostic" not in json.dumps(result)
    expected = [call("game-status")]
    if action == "game-preflight":
        expected.append(call("game-preflight", PACKAGE))
    assert send.call_args_list == expected


def test_partial_file_removed_on_write_failure(tmp_path, monkeypatch):
    import android_ui

    def fail_write(_fd, _view):
        raise OSError("no space")

    path = tmp_path / "output.png"
    monkeypatch.setattr(android_ui.os, "write", fail_write)
    with pytest.raises(android_ui.Failure, match="invalid_output"):
        android_ui.write_new_file(path, b"dummy")
    assert not path.exists()
