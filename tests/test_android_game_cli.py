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


def test_preflight_stability_vocabulary_requires_opt_in(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "workloads/android")
    )
    import seeker_play

    checks = android_ui.GAME_STABILITY_CHECKS
    assert checks == frozenset(seeker_play._STABILITY.values())
    assert "controls_clear" not in checks
    for code in checks:
        with pytest.raises(android_ui.Failure, match="invalid_reply"):
            android_ui.parse_game_preflight({"check": code})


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
        "input_changed",
        "observer_busy",
        "observer_initial",
        "observer_changed",
        "window_changed",
        "controls_changed",
        "identity_changed",
        "changing",
        "controls_policy",
        "controls_clear",
    ],
)
def test_explain_preflight_keeps_pinned_identity_and_one_check(phone, capsys, check):
    state, send = phone
    state["game-preflight"] = {"check": check}
    ok = check == "controls_clear"
    result = run(
        capsys, "game", "--expect", PACKAGE, "preflight", "--explain", success=ok
    )
    expected = {"ok": ok, "check": check}
    if not ok:
        expected["error"] = "game_preflight_blocked"
    assert result == expected
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", PACKAGE, "explain"),
    ]


def test_explain_preflight_rejects_unpinned_or_mismatched_game(phone, capsys):
    _, send = phone
    result = run(capsys, "game", "preflight", "--explain", success=False)
    assert result == {"ok": False, "error": "expected_game_required"}
    send.assert_not_called()
    result = run(
        capsys,
        "game",
        "--expect",
        "org.other.game",
        "preflight",
        "--explain",
        success=False,
    )
    assert result == {"ok": False, "error": "wrong_game"}
    assert send.call_args_list == [call("game-status")]


def test_explain_preflight_stops_on_legacy_controller_refusal(phone, capsys):
    state, send = phone
    state["game-preflight"] = bridge.ToolError(
        "Game operation unavailable. Check the game and request a new frame."
    )
    assert run(
        capsys, "game", "--expect", PACKAGE, "preflight", "--explain", success=False
    ) == {"ok": False, "error": "game_frame_unavailable"}
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", PACKAGE, "explain"),
    ]


@pytest.mark.parametrize(
    "reply",
    [
        {"check": "observer_busy "},
        {"check": "snapshot_policy"},
        {"check": "controls_clear", "other": "sensitive"},
        {"check": ["observer_changed"]},
    ],
)
def test_explain_preflight_rejects_untrusted_details(phone, capsys, reply):
    state, send = phone
    state["game-preflight"] = reply
    assert run(
        capsys, "game", "--expect", PACKAGE, "preflight", "--explain", success=False
    ) == {"ok": False, "error": "invalid_reply"}
    assert send.call_count == 2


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


GAME_A = "com.acme.racer"
GAME_B = "org.example.puzzle"
OBSERVE_FRAME = "abcdef0123456789abcdef01"
PINNED = ("game", "--expect", GAME_A)
GESTURES = [
    (["tap", "--frame", FRAME, "1", "2"], call("game-tap", FRAME, 1, 2)),
    (
        ["swipe", "--frame", FRAME, "1", "2", "3", "4"],
        call("game-swipe", FRAME, 1, 2, 3, 4, 350),
    ),
    (["back", "--frame", FRAME], call("game-back", FRAME)),
]


def ready_status(package, width=600, height=1335):
    return {**READY, "package": package, "width": width, "height": height}


@pytest.fixture
def observation(phone, monkeypatch, tmp_path):
    """Use a private stand-in for /dev/shm without enumerating other sessions."""
    state, send = phone
    state["game-status"] = ready_status(GAME_A)
    state["game-preflight"] = {"check": "controls_clear"}
    state["game-screen"] = screen_reply(package=GAME_A)
    create = android_ui.mkdtemp

    def private_dir(*, prefix, dir):
        assert dir == "/dev/shm" and prefix == "android-game-"
        return create(prefix=prefix, dir=tmp_path)

    monkeypatch.setattr(android_ui, "mkdtemp", private_dir)
    return state, send, tmp_path


def test_observe_requires_expect_without_rpc(phone, capsys):
    _, send = phone
    result = run(capsys, "game", "observe", success=False)
    assert result == {"ok": False, "error": "expected_game_required"}
    send.assert_not_called()


@pytest.mark.parametrize(
    "package",
    [
        "",
        "game",
        "com.example.game!",
        ".com.example",
        "com..example",
        "com.example.",
        "1com.example",
        "x." + "a" * 159,
        "com.android.vending",
        "com.google.android.gms",
        "com.android.systemui",
        "com.yuurewards.app",
        "android.foo",
        "com.android.foo",
        "com.google.android.foo",
    ],
)
def test_expect_observe_rejects_invalid_or_protected_package(phone, capsys, package):
    _, send = phone
    result = run(capsys, "game", "--expect", package, "observe", success=False)
    assert result == {"ok": False, "error": "invalid_package"}
    send.assert_not_called()


@pytest.mark.parametrize("package", [GAME_A, GAME_B])
@pytest.mark.parametrize("width,height", [(600, 1335), (1335, 600)])
def test_expect_observe_writes_private_frame(
    observation, capsys, package, width, height
):
    state, send, root = observation
    state["game-status"] = ready_status(package, width, height)
    state["game-screen"] = screen_reply(
        width, height, package=package, frame=OBSERVE_FRAME
    )
    result = run(capsys, "game", "--expect", package, "observe")
    path = Path(result["path"])
    assert result == {
        "ok": True,
        "package": package,
        "width": width,
        "height": height,
        "frame": OBSERVE_FRAME,
        "path": str(path),
    }
    assert path.parent.parent == root and path.name == "game.png"
    assert stat.S_ISDIR(path.parent.lstat().st_mode)
    assert stat.S_IMODE(path.parent.stat().st_mode) & 0o777 == 0o700
    assert stat.S_ISREG(path.lstat().st_mode)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_bytes() == make_png(width, height)
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", package),
        call("game-screen", package),
    ]
    path.unlink()
    path.parent.rmdir()
    assert not list(root.iterdir())


@pytest.mark.parametrize("stage", ["mkdir", "write", "partial"])
def test_observe_storage_failure_is_private(observation, capsys, monkeypatch, stage):
    _, send, root = observation
    if stage == "mkdir":
        monkeypatch.setattr(
            android_ui, "mkdtemp", Mock(side_effect=OSError("private path"))
        )
    elif stage == "write":
        monkeypatch.setattr(
            android_ui.os, "write", Mock(side_effect=OSError("disk full"))
        )
    else:

        def interrupted(path, data, *, deliver):
            # A different file could have arrived. Never remove it recursively.
            (path.parent / "unrelated").touch()
            raise android_ui.Failure("invalid_output")

        monkeypatch.setattr(android_ui, "write_new_file", interrupted)
    result = run(capsys, *PINNED, "observe", success=False)
    assert result == {
        "ok": False,
        "error": "check_partial_output" if stage == "partial" else "invalid_output",
    }
    assert send.call_count == 3
    if stage == "partial":
        assert len(list(root.glob("*/unrelated"))) == 1
    else:
        assert not list(root.iterdir())


@pytest.mark.parametrize(
    "error", [BrokenPipeError(), OSError("closed"), ValueError("closed")]
)
def test_observe_discards_undeliverable_image(observation, monkeypatch, capsys, error):
    _, send, root = observation
    echo = Mock(side_effect=error)
    monkeypatch.setattr(cli.click, "echo", echo)
    assert cli.main(["--json", *PINNED, "observe"]) == 1
    assert send.call_count == 3
    echo.assert_called_once()
    assert not list(root.iterdir())
    assert capsys.readouterr() == ("", "")


def test_failed_delivery_does_not_unlink_a_replacement(observation, monkeypatch):
    _, _, root = observation

    def replace_before_error(payload):
        path = Path(json.loads(payload)["path"])
        assert path.parent.parent == root
        path.unlink()
        path.write_bytes(b"other")
        raise BrokenPipeError

    def deliver(payload):
        if json.loads(payload)["ok"]:
            replace_before_error(payload)
        else:
            assert json.loads(payload)["error"] == "check_partial_output"

    monkeypatch.setattr(cli.click, "echo", deliver)
    assert cli.main(["--json", *PINNED, "observe"]) == 1
    [path] = root.glob("*/game.png")
    assert path.read_bytes() == b"other"


@pytest.mark.parametrize("args", [["observe"], *[args for args, _ in GESTURES]])
def test_pinned_commands_respect_gesture_lock(phone, capsys, args):
    _, send = phone
    with Path(cli.__file__).open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = run(capsys, *PINNED, *args, success=False)
    assert result == {"ok": False, "error": "cli_busy"}
    send.assert_not_called()


@pytest.mark.parametrize("args", [["observe"], *[args for args, _ in GESTURES]])
@pytest.mark.parametrize("state_name", sorted(android_ui.GAME_STATES))
def test_pinned_commands_require_ready_status(observation, capsys, state_name, args):
    state, send, root = observation
    state["game-status"] = {"state": state_name}
    assert run(capsys, *PINNED, *args, success=False) == {
        "ok": False,
        "error": state_name,
    }
    assert not list(root.iterdir())
    assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize(
    "verb,reply,error",
    [
        *(
            ("game-status", reply, error)
            for reply, error in [
                (bridge.ToolError("Private mode. Operator in control."), "private"),
                (bridge.ToolError("Game check unavailable."), "game_check_unavailable"),
                (bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
                (None, "invalid_reply"),
                ({"state": "ready", "package": GAME_A}, "invalid_reply"),
                (
                    {
                        "state": "ready",
                        "package": GAME_A,
                        "width": 601,
                        "height": 1335,
                    },
                    "invalid_reply",
                ),
                (
                    {**ready_status(GAME_A), "extra": "private diagnostic"},
                    "invalid_reply",
                ),
                ({"state": "unknown"}, "invalid_reply"),
            ]
        ),
        *(
            ("game-preflight", reply, error)
            for reply, error in [
                (bridge.ToolError("Private mode. Operator in control."), "private"),
                (bridge.ToolError("Game check unavailable."), "game_check_unavailable"),
                (bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
                (None, "invalid_reply"),
                ({}, "invalid_reply"),
                ({"check": []}, "invalid_reply"),
                ({"check": "ready"}, "invalid_reply"),
                ({"check": "controls_clear "}, "invalid_reply"),
                ({"check": "controls_clear", "package": GAME_A}, "invalid_reply"),
                (
                    {"check": "controls_policy", "extra": "private diagnostic"},
                    "invalid_reply",
                ),
            ]
        ),
        *(
            ("game-screen", reply, error)
            for reply, error in [
                (bridge.ToolError("Private mode. Operator in control."), "private"),
                (
                    bridge.ToolError("Game capture failed. controls_policy extra"),
                    "bridge_unavailable",
                ),
                (bridge.ToolError("private diagnostic detail"), "bridge_unavailable"),
                (None, "invalid_reply"),
                ({}, "invalid_reply"),
                (
                    screen_reply(package=GAME_A) | {"extra": "private diagnostic"},
                    "invalid_reply",
                ),
                (screen_reply(package=GAME_B), "invalid_reply"),
                (screen_reply(package=GAME_A) | {"width": 601}, "invalid_reply"),
                (
                    screen_reply(package=GAME_A) | {"frame": FRAME.upper()},
                    "invalid_reply",
                ),
                (
                    screen_reply(package=GAME_A) | {"png": "not-base64!"},
                    "invalid_reply",
                ),
                (screen_reply(package=GAME_A) | {"png": ""}, "invalid_reply"),
                (
                    {
                        k: v
                        for k, v in screen_reply(package=GAME_A).items()
                        if k != "png"
                    },
                    "invalid_reply",
                ),
                (
                    screen_reply(
                        image=make_png(1335, 600), package=GAME_A, frame=OBSERVE_FRAME
                    ),
                    "invalid_reply",
                ),
            ]
        ),
    ],
)
def test_observe_rejects_malformed_or_lost_reply(
    observation, capsys, verb, reply, error
):
    state, send, root = observation
    state[verb] = reply
    result = run(capsys, *PINNED, "observe", success=False)
    assert result == {"ok": False, "error": error}
    assert not list(root.iterdir())
    sequence = [
        call("game-status"),
        call("game-preflight", GAME_A),
        call("game-screen", GAME_A),
    ]
    assert (
        send.call_args_list
        == sequence[: ["game-status", "game-preflight", "game-screen"].index(verb) + 1]
    )


@pytest.mark.parametrize("check", sorted(android_ui.GAME_PREFLIGHT_CHECKS))
@pytest.mark.parametrize("verb", ["preflight", "observe"])
def test_pinned_controls_denials_stop_before_capture(observation, capsys, check, verb):
    state, send, root = observation
    state["game-preflight"] = {"check": check}
    result = run(capsys, *PINNED, verb, success=False)
    assert result == {"ok": False, "error": "game_preflight_blocked", "check": check}
    assert not list(root.iterdir())
    assert send.call_args_list == [call("game-status"), call("game-preflight", GAME_A)]


@pytest.mark.parametrize("check", sorted(android_ui.CAPTURE_CHECKS))
def test_observe_capture_denials_leave_no_image(observation, capsys, check):
    state, send, root = observation
    state["game-screen"] = bridge.ToolError("Game capture failed. " + check)
    result = run(capsys, *PINNED, "observe", success=False)
    assert result == {"ok": False, "error": "game_frame_unavailable", "check": check}
    assert not list(root.iterdir())
    assert send.call_args_list == [
        call("game-status"),
        call("game-preflight", GAME_A),
        call("game-screen", GAME_A),
    ]


def test_expect_scoped_keep_awake_uses_expected_package(phone, capsys, monkeypatch):
    state, send = phone
    state["game-status"] = ready_status(GAME_A)
    tick = [0.0]
    delays = []

    def advance(delay):
        delays.append(delay)
        tick[0] += delay

    from android_ui import time as ui_time

    monkeypatch.setattr(ui_time, "monotonic", lambda: tick[0])
    monkeypatch.setattr(ui_time, "time_ns", lambda: int((tick[0] + 1) * 1_000_000_000))
    monkeypatch.setattr(ui_time, "sleep", advance)
    result = run(
        capsys,
        "game",
        "--expect",
        GAME_A,
        "keep-awake",
        "--seconds",
        "1",
    )
    assert result == {"ok": True, "signals": 1}
    assert delays == [1]
    assert send.call_args_list == [
        call("game-status"),
        call("game-activity", GAME_A, 2000),
    ]


@pytest.mark.parametrize("package", [GAME_A, GAME_B])
@pytest.mark.parametrize("args,gesture", GESTURES)
def test_pinned_gesture_once_and_stop_on_switch(capsys, phone, package, args, gesture):
    state, send = phone
    state["game-status"] = ready_status(package)
    assert run(capsys, "game", "--expect", package, *args) == {"ok": True}
    assert send.call_args_list == [call("game-status"), gesture]
    send.reset_mock()
    state["game-status"] = dict(READY)
    assert run(capsys, "game", "--expect", package, *args, success=False) == {
        "ok": False,
        "error": "wrong_game",
    }
    assert send.call_args_list == [call("game-status")]


@pytest.mark.parametrize("args,gesture", GESTURES)
def test_pinned_gesture_validates_frame_before_rpc(phone, capsys, args, gesture):
    _, send = phone
    invalid = [args[0], "--frame", FRAME.upper(), *args[3:]]
    assert run(capsys, *PINNED, *invalid, success=False) == {
        "ok": False,
        "error": "invalid_frame",
    }
    send.assert_not_called()


@pytest.mark.parametrize("args,gesture", GESTURES)
@pytest.mark.parametrize(
    "reply",
    [
        bridge.ToolError("lost reply"),
        {"ok": 1},
        {"ok": True, "extra": "private diagnostic"},
        None,
    ],
)
def test_pinned_gesture_unknown_effect_never_retries(
    phone, capsys, args, gesture, reply
):
    state, send = phone
    state["game-status"] = ready_status(GAME_A)
    state["game-" + args[0]] = reply
    result = run(capsys, *PINNED, *args, success=False)
    assert result == {"ok": False, "error": "check_before_retry", "effect": "unknown"}
    assert send.call_args_list == [call("game-status"), gesture]


@pytest.mark.parametrize(
    "args",
    [
        ["status"],
        ["preflight"],
        ["observe"],
        ["screenshot"],
        ["keep-awake", "--seconds", "1"],
    ],
)
def test_pinned_reads_and_activity_stop_on_switch(observation, capsys, args):
    state, send, root = observation
    state["game-status"] = ready_status(GAME_B)
    if args == ["screenshot"]:
        args = [*args, "--output", str(root / "out.png")]
    assert run(capsys, *PINNED, *args, success=False) == {
        "ok": False,
        "error": "wrong_game",
    }
    assert not list(root.iterdir())
    assert send.call_args_list == [call("game-status")]


def test_pinned_status_preflight_and_custom_output(observation, capsys):
    state, send, root = observation
    assert run(capsys, *PINNED, "status") == {"ok": True, **ready_status(GAME_A)}
    assert run(capsys, *PINNED, "preflight") == {"ok": True, "check": "controls_clear"}
    path = root / "custom.png"
    run(capsys, *PINNED, "screenshot", "--output", str(path))
    assert path.read_bytes() == make_png()
    state["game-screen"] = screen_reply(package=GAME_B)
    other = root / "other.png"
    result = run(capsys, *PINNED, "screenshot", "--output", str(other), success=False)
    assert result == {"ok": False, "error": "invalid_reply"}
    assert not other.exists()
    assert send.call_args_list == [
        call("game-status"),
        call("game-status"),
        call("game-preflight", GAME_A),
        call("game-status"),
        call("game-screen", GAME_A),
        call("game-status"),
        call("game-screen", GAME_A),
    ]


def test_expect_rejects_on_diagnose_without_rpc(phone, capsys):
    _, send = phone
    result = run(capsys, *PINNED, "diagnose", success=False)
    assert result["error"] == "usage"
    send.assert_not_called()


def test_return_yuu_requires_pinned_game_and_bound_frame(phone, capsys):
    state, send = phone
    args = ("return-yuu", "--frame", FRAME)
    assert (
        run(capsys, "game", *args, success=False)["error"] == "expected_game_required"
    )
    assert (
        run(capsys, *PINNED, "return-yuu", "--frame", "bad", success=False)["error"]
        == "invalid_frame"
    )
    send.assert_not_called()
    assert run(capsys, *PINNED, *args, success=False)["error"] == "wrong_game"
    assert send.call_args_list == [call("game-status")]
    state["game-status"] = ready_status(GAME_A)
    send.reset_mock()
    assert run(capsys, *PINNED, *args) == {"ok": True}
    assert send.call_args_list == [
        call("game-status"),
        call("game-return-yuu", FRAME, GAME_A),
    ]


@pytest.mark.parametrize(
    "data",
    [{"count": 0}, {"count": 1, "only_package": GAME_A}, {"count": 2}, {"count": 32}],
)
def test_game_count_never_requests_a_launch_or_view(phone, capsys, data):
    state, send = phone
    state["play-count"] = data
    assert run(capsys, "yuu", "game-count") == {"ok": True, **data}
    assert send.call_args_list == [call("play-count")]


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"count": False},
        {"count": -1},
        {"count": 33},
        {"count": 1},
        {"count": 1, "only_package": "com.android.vending"},
        {"count": 1, "only_package": android_ui.YUU},
        {"count": 1, "only_package": "example.game;cmd"},
        {"count": 1, "only_package": GAME_A, "selection": FRAME},
        {"count": 2, "only_package": GAME_A},
        {"count": 2, "packages": [GAME_A, GAME_B]},
    ],
)
def test_game_count_rejects_malformed_or_excess_results(phone, capsys, data):
    state, send = phone
    state["play-count"] = data
    assert run(capsys, "yuu", "game-count", success=False) == {
        "ok": False,
        "error": "invalid_reply",
    }
    assert send.call_args_list == [call("play-count")]


@pytest.mark.parametrize("names", [[], [GAME_A], [GAME_A, GAME_B]])
def test_playtime_choices_return_only_exact_game_names(phone, capsys, names):
    state, send = phone
    state["play-games"] = {"packages": names}
    if names:
        state["play-games"]["selection"] = FRAME
    assert run(capsys, "yuu", "installed-games") == {"ok": True, **state["play-games"]}
    assert send.call_args_list == [call("play-games")]


@pytest.mark.parametrize(
    "reason,expected",
    [
        *((code, code) for code in sorted(android_ui.PLAY_TAB_CHECKS)),
        ("Cannot verify the yuu Play tab.", "play_tab_unverified"),
        ("Too many visible items to verify.", "navigation_limit"),
        ("Cannot verify Playtime task.", "play_task_unverified"),
        ("Playtime verification timed out.", "play_check_timeout"),
        ("Display activity expired.", "play_check_timeout"),
        ("Invalid request or timed out device operation.", "controller_rejected"),
        ("Cannot verify Playtime task. extra", "bridge_unavailable"),
        ("play_tabs_bounds private detail", "bridge_unavailable"),
        ("play_unknown", "bridge_unavailable"),
    ],
)
def test_playtime_failure_only_returns_fixed_denials(phone, capsys, reason, expected):
    state, send = phone
    state["play-games"] = bridge.ToolError(reason)
    assert run(capsys, "yuu", "installed-games", success=False) == {
        "ok": False,
        "error": expected,
    }
    assert send.call_args_list == [call("play-games")]


@pytest.mark.parametrize(
    "reply",
    [
        None,
        {},
        [],
        {"packages": [], "selection": FRAME},
        {"packages": [GAME_A]},
        {"packages": [GAME_B, GAME_A], "selection": FRAME},
        {"packages": [GAME_A, GAME_A], "selection": FRAME},
        {"packages": ["com.android.vending"], "selection": FRAME},
        {"packages": [android_ui.YUU], "selection": FRAME},
        {"packages": [GAME_A], "selection": FRAME, "detail": "private"},
        {"packages": [GAME_A], "selection": "opaque"},
        {"packages": ["example.game;cmd"], "selection": FRAME},
        {"packages": [None], "selection": FRAME},
        {"packages": [f"example.game{x:02d}" for x in range(33)], "selection": FRAME},
    ],
)
def test_bad_playtime_choices_are_sanitized(phone, capsys, reply):
    state, send = phone
    state["play-games"] = reply
    assert run(capsys, "yuu", "installed-games", success=False) == {
        "ok": False,
        "error": "invalid_reply",
    }
    assert send.call_args_list == [call("play-games")]


def test_only_valid_explicit_start_sends_one_request(phone, capsys):
    _, send = phone
    for package, ref in [
        (android_ui.YUU, FRAME),
        ("android.provider", FRAME),
        ("other.game;exit", FRAME),
        (GAME_A, "bad"),
    ]:
        result = run(
            capsys,
            "yuu",
            "start-game",
            "--expect",
            package,
            "--selection",
            ref,
            success=False,
        )
        assert result["error"] in ("invalid_package", "invalid_selection")
    send.assert_not_called()
    assert run(
        capsys, "yuu", "start-game", "--expect", GAME_A, "--selection", FRAME
    ) == {"ok": True}
    assert send.call_args_list == [call("play-start", GAME_A, FRAME)]


@pytest.mark.parametrize(
    "action,args",
    [
        ("game-return-yuu", [*PINNED, "return-yuu", "--frame", FRAME]),
        ("play-start", ["yuu", "start-game", "--expect", GAME_A, "--selection", FRAME]),
    ],
)
def test_lost_game_switch_never_replays(phone, capsys, action, args):
    state, send = phone
    state["game-status"] = ready_status(GAME_A)
    state[action] = bridge.ToolError("private diagnostic detail")
    assert run(capsys, *args, success=False) == {
        "ok": False,
        "error": "check_before_retry",
        "effect": "unknown",
    }
    assert sum(c.args[0] == action for c in send.call_args_list) == 1
