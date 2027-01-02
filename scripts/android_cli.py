"""CLI-Anything style entry point for the T3 Android bridge."""

import fcntl
import json
import re
import shlex
import sys
import time
from pathlib import Path
from typing import Any

import click

if __name__ == "__main__":
    # -I ignores PYTHONPATH and the working directory. Load the reviewed siblings.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from android_ui import (
    HEIGHT,
    PACKAGE,
    PRIVATE,
    WIDTH,
    YUU,
    CheckRefused,
    Failure,
    Phone,
    diagnostics,
    validate_frame,
    validate_game_package,
)


def require_lock(lock: Any) -> None:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Failure("cli_busy") from None


@click.group(
    invoke_without_command=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.option("--json", "compact", is_flag=True, help="Emit one compact JSON object.")
@click.option(
    "--app",
    default=YUU,
    show_default=True,
    help="Require this foreground package for UI commands.",
)
@click.option(
    "--timeout",
    type=click.IntRange(0, 60),
    default=20,
    show_default=True,
    help="Seconds per wait. Zero makes one observation without retrying.",
)
@click.pass_context
def cli(ctx: click.Context, compact: bool, app: str, timeout: int) -> Any:
    """Operate the T3 Android test phone. Never supply secrets or sign-in data."""
    ctx.obj, in_repl = ctx.obj
    if in_repl and ctx.invoked_subcommand == "repl":
        raise Failure("nested_repl")
    if (
        ctx.invoked_subcommand == "game"
        and ctx.get_parameter_source("app") is not click.core.ParameterSource.DEFAULT
    ):
        raise Failure("wrong_app")
    if len(app) > 128 or not PACKAGE.fullmatch(app):
        raise Failure("invalid_app")
    if app in ("com.android.vending", "com.google.android.gms", "com.android.systemui"):
        raise Failure("protected_app")
    if ctx.invoked_subcommand == "yuu" and app != YUU:
        raise Failure("wrong_app")
    ctx.obj.app = app
    ctx.obj.timeout = timeout
    if ctx.invoked_subcommand in ("yuu", "tap", "swipe", "key"):
        # Serialize compound gestures from this install without persisting UI state.
        lock = ctx.with_resource(Path(__file__).open("rb"))  # noqa: SIM115 - Click owns the context
        require_lock(lock)
    if ctx.invoked_subcommand is None:
        if compact:
            return {"commands": sorted(cli.commands)}
        click.echo(ctx.get_help())
    return None


@cli.command()
def status() -> Any:
    """Check private mode, boot, Play Store and yuu availability."""
    return diagnostics("status")


@cli.command()
def health() -> Any:
    """Read bounded device diagnostics without capturing the screen."""
    return diagnostics("health")


@cli.command()
@click.pass_obj
def snapshot(phone: Phone) -> Any:
    """Show controls, stable IDs and known navigation labels. Omit free text."""
    phone.ready()
    screen = phone.screen()
    items = []
    for node in screen.nodes:
        item = node.summary(phone.app)
        if node.clickable or "id" in item or "text" in item:
            items.append(item)
    return {
        "app": phone.app,
        "truncated": screen.truncated,
        "elements": items,
    }


def selector(text: str | None, rid: str | None) -> None:
    if not (text or rid) or any(
        s is not None
        and (
            not 0 < len(s) < 160
            or not s.isprintable()
            or PRIVATE.search(s)
            or re.search(r"@|://|\d{4,}", s)
        )
        for s in (text, rid)
    ):
        raise Failure("invalid_selector")


@cli.command()
@click.option("--text", help="Exact text or accessibility description.")
@click.option(
    "--id", "rid", help="Exact resource ID. Combine with --text to narrow matches."
)
@click.pass_obj
def wait(phone: Phone, text: str | None, rid: str | None) -> Any:
    """Wait for a visible match. Only read the screen."""
    selector(text, rid)
    phone.ready()
    screen = phone.wait(lambda s: s.has(text, rid))
    return {
        "matches": sum(n.matches(text, rid) for n in screen.nodes),
        "truncated": screen.truncated,
    }


@cli.command()
@click.option("--text", help="Exact visible text or accessibility description.")
@click.option("--id", "rid", help="Exact resource ID.")
@click.option("--expect", help="Require exact text to appear after tapping once.")
@click.option(
    "--dry-run", is_flag=True, help="Resolve and show the target without touching it."
)
@click.pass_obj
def tap(
    phone: Phone, text: str | None, rid: str | None, expect: str | None, dry_run: bool
) -> Any:
    """Tap a unique, enabled target after checking it again."""
    selector(text, rid)
    if expect is not None:
        selector(expect, None)
    phone.ready()
    target = phone.tap(phone.screen(), text, rid, dry_run=dry_run, expect=expect)
    if dry_run:
        return {"dry_run": True, "target": target.summary(phone.app)}
    return {"tapped": True, "verified": expect is not None}


@cli.command()
@click.argument("direction", type=click.Choice(["up", "down", "left", "right"]))
@click.pass_obj
def swipe(phone: Phone, direction: str) -> Any:
    """Swipe once inside the current portrait viewport."""
    phone.ready()
    screen = phone.screen()
    if not screen.nodes or screen.truncated:
        raise Failure("check_screen")
    width, height = screen.viewport
    x1, y1, x2, y2 = (
        (360, 990, 360, 350) if direction in ("up", "down") else (590, 640, 130, 640)
    )
    x1, y1, x2, y2 = (
        round(x1 * width / WIDTH),
        round(y1 * height / HEIGHT),
        round(x2 * width / WIDTH),
        round(y2 * height / HEIGHT),
    )
    if direction in ("down", "right"):
        x1, y1, x2, y2 = x2, y2, x1, y1
    phone.send("swipe", x1, y1, x2, y2, 500)
    return {"swiped": direction}


@cli.command()
@click.argument("name", type=click.Choice(["back", "home", "wake"]))
@click.pass_obj
def key(phone: Phone, name: str) -> Any:
    """Navigate once or wake a confirmed sleeping display. Never unlock."""
    phone.ready(wake=name == "wake")
    if name != "wake" and not phone.screen().nodes:
        raise Failure("check_screen")
    phone.send(name)
    return {"key": name}


@cli.command("keep-awake")
@click.option(
    "--seconds",
    type=click.IntRange(1, 600),
    required=True,
    help="Session length, at most ten minutes.",
)
@click.pass_obj
def keep_awake(phone: Phone, seconds: int) -> Any:
    """Hold an unlocked Seeker on verified yuu pages. Never wake or unlock it."""
    if phone.app != YUU:
        raise Failure("wrong_app")
    # The controller checks power and keyguard before any foreground reads.
    phone.preflight()
    if phone.viewport != (1200, 2670):
        raise Failure("unsupported_device")
    # Keep the CLI running for the session. Holding no gesture lock while
    # waiting lets the owner and normal CLI commands use the bridge.
    deadline = time.monotonic() + seconds
    signals = 0
    while (now := time.monotonic()) < deadline:
        phone.send("keep-awake")
        signals += 1
        delay = min(now + 10, deadline) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
    return {"signals": signals}


@cli.group()
@click.option(
    "--expect",
    metavar="PACKAGE",
    help="Require this exact foreground game. Never launches or switches apps.",
)
@click.pass_context
def game(ctx: click.Context, expect: str | None) -> None:
    """Operate one verified foreground game frame without general app access."""
    if expect is not None:
        if ctx.invoked_subcommand == "diagnose":
            raise click.UsageError("diagnose is identity-only")
        ctx.obj.expected_game = validate_game_package(expect, "invalid_package")


@game.command("status")
@click.pass_obj
def game_status(phone: Phone) -> Any:
    """Identify a foreground Play game. Capture and input have separate checks."""
    return phone.game_status()


@game.command("diagnose")
@click.pass_obj
def game_diagnose(phone: Phone) -> Any:
    """Report one failed status check without returning the app or screen."""
    return phone.game_diagnose()


@game.command("preflight")
@click.option(
    "--explain",
    is_flag=True,
    help="With --expect, identify the failed stability check without reading pixels.",
)
@click.pass_obj
def game_preflight(phone: Phone, explain: bool) -> Any:
    """Check game control readiness once without capturing or touching it."""
    return phone.game_preflight(explain=explain)


@game.command("observe")
@click.pass_context
def game_observe(ctx: click.Context) -> None:
    """With game --expect PACKAGE, check controls and save one private PNG."""
    compact = ctx.find_root().params["compact"]
    with Path(__file__).open("rb") as lock:
        require_lock(lock)
        phone: Phone = ctx.obj
        phone.game_observe(lambda result: emit({"ok": True, **result}, compact))


@game.command("screenshot")
@click.option("--output", required=True, help="New file path for the PNG frame.")
@click.pass_obj
def game_screenshot(phone: Phone, output: str) -> Any:
    """Save one verified game frame to a new 0600 PNG file."""
    return phone.game_screenshot(output)


def game_action(
    phone: Phone, action: str, frame: str, *args: int | str
) -> dict[str, Any]:
    frame = validate_frame(frame, "invalid_frame")
    with Path(__file__).open("rb") as lock:
        require_lock(lock)
        if phone.expected_game is not None:
            # Status preserves a matching frame. Preflight would consume it.
            phone.require_game()
        phone.send(action, frame, *args)
    return {}


@game.command("tap")
@click.option(
    "--frame", required=True, help="24-hex frame reference from a screenshot."
)
@click.argument("x", type=click.IntRange(min=0))
@click.argument("y", type=click.IntRange(min=0))
@click.pass_obj
def game_tap(phone: Phone, frame: str, x: int, y: int) -> Any:
    """Tap once inside the verified game frame. Never retry."""
    return game_action(phone, "game-tap", frame, x, y)


@game.command("swipe")
@click.option(
    "--frame", required=True, help="24-hex frame reference from a screenshot."
)
@click.argument("x1", type=click.IntRange(min=0))
@click.argument("y1", type=click.IntRange(min=0))
@click.argument("x2", type=click.IntRange(min=0))
@click.argument("y2", type=click.IntRange(min=0))
@click.option(
    "--duration-ms",
    type=click.IntRange(80, 1000),
    default=350,
    show_default=True,
    help="Swipe duration in milliseconds.",
)
@click.pass_obj
def game_swipe(
    phone: Phone,
    frame: str,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    duration_ms: int,
) -> Any:
    """Swipe once inside the verified game frame. Never retry."""
    return game_action(phone, "game-swipe", frame, x1, y1, x2, y2, duration_ms)


@game.command("back")
@click.option(
    "--frame", required=True, help="24-hex frame reference from a screenshot."
)
@click.pass_obj
def game_back(phone: Phone, frame: str) -> Any:
    """Send Android Back once to the verified foreground game frame. Never retry."""
    return game_action(phone, "game-back", frame)


@game.command("return-yuu")
@click.option("--frame", required=True, help="Single-use frame from the intended game.")
@click.pass_obj
def game_return_yuu(phone: Phone, frame: str) -> Any:
    """Leave a verified game for yuu once. Requires game --expect PACKAGE."""
    if phone.expected_game is None:
        raise Failure("expected_game_required")
    return game_action(phone, "game-return-yuu", frame, phone.expected_game)


@game.command("keep-awake")
@click.option(
    "--seconds",
    type=click.IntRange(1, 600),
    required=True,
    help="Session length, at most ten minutes.",
)
@click.pass_obj
def game_keep_awake(phone: Phone, seconds: int) -> Any:
    """Send one display activity signal every 15 seconds without a CLI lock."""
    return phone.game_keep_awake(seconds)


@cli.group()
def yuu() -> None:
    """Navigate yuu and select a verified, already installed Play game."""


@yuu.command()
@click.option(
    "--trusted-cover",
    is_flag=True,
    help="Ask Android once to clear an already trusted yuu cover. No credentials.",
)
@click.pass_obj
def resume(phone: Phone, trusted_cover: bool) -> Any:
    """Wake once if asleep and verify the existing yuu page."""
    return {"app": YUU, **phone.resume_yuu(trusted_cover=trusted_cover)}


@yuu.command("recent-game")
@click.pass_obj
def recent_game(phone: Phone) -> Any:
    """Identify a single recent Play game on the Seeker. No UI, wake or launch."""
    return phone.recent_game()


@yuu.command("game-count")
@click.pass_obj
def game_count(phone: Phone) -> Any:
    """Count eligible Play games. A single match includes its package. No input."""
    return phone.game_count()


@yuu.command("installed-games")
@click.pass_obj
def installed_games(phone: Phone) -> Any:
    """From yuu Playtime, list installed Play games. No eligibility inference."""
    return phone.installed_games()


@yuu.command("start-game")
@click.option("--expect", required=True, metavar="PACKAGE", help="Exact listed game.")
@click.option(
    "--selection", required=True, help="Single-use reference from installed-games."
)
@click.pass_obj
def start_game(phone: Phone, expect: str, selection: str) -> Any:
    """Open one verified game from Playtime. Check game status after dispatch."""
    package = validate_game_package(expect, "invalid_package")
    phone.send("play-start", package, validate_frame(selection, "invalid_selection"))
    return {}


@yuu.command("open")
@click.pass_obj
def open_app(phone: Phone) -> Any:
    """Open yuu if necessary and verify its UI."""
    phone.open_yuu()
    return {"app": YUU}


@yuu.command()
@click.option(
    "--active", is_flag=True, help="Inspect the Active tab instead of the catalogue."
)
@click.pass_obj
def games(phone: Phone, active: bool) -> Any:
    """Check yuu Play from the Traditional Chinese home screen or Playtime."""
    return phone.games(active)


@cli.command()
@click.pass_context
def repl(ctx: click.Context) -> None:
    """Interactive mode with no persistent history. Type help or exit."""
    if not sys.stdin.isatty():
        raise Failure("terminal_required")
    defaults = ["--app", ctx.obj.app, "--timeout", str(ctx.obj.timeout)]
    compact = ctx.find_root().params["compact"]
    if compact:
        defaults.append("--json")
    while True:
        try:
            click.echo("android> ", nl=False, err=True)
            args = shlex.split(input(""))
        except EOFError:
            break
        except ValueError:
            click.echo(
                '{"ok":false,"error":"usage"}' if compact else "Invalid quoting."
            )
            continue
        if args in (["exit"], ["quit"]):
            break
        if args:
            main(["--help"] if args == ["help"] else [*defaults, *args], in_repl=True)


class OutputUnavailable(Exception):
    """The CLI cannot deliver a result to the caller."""


def emit(body: dict[str, Any], compact: bool) -> None:
    payload = json.dumps(
        body,
        ensure_ascii=False,
        indent=None if compact else 2,
        separators=(",", ":") if compact else None,
    )
    if sys.stdout is None or sys.stdout.closed:
        raise OutputUnavailable
    try:
        click.echo(payload)
    except (OSError, ValueError):
        raise OutputUnavailable from None


def main(argv: list[str], *, in_repl: bool = False) -> int:
    try:
        return dispatch(argv, in_repl=in_repl)
    except OutputUnavailable:
        return 1


def dispatch(argv: list[str], *, in_repl: bool) -> int:
    if not argv and sys.stdin.isatty():
        argv = ["repl"]
    phone = Phone()
    code = 0
    try:
        result = cli.main(
            args=argv,
            prog_name="cli-anything-android",
            standalone_mode=False,
            obj=(phone, in_repl),
        )
        if not isinstance(result, dict):
            return 0
        body = {"ok": True, **result}
    except (click.ClickException, click.Abort):
        body, code = (
            {"ok": False, "error": "usage", "hint": "cli-anything-android --help"},
            2,
        )
    except Failure as err:
        body, code = {"ok": False, "error": str(err)}, 1
        if isinstance(err, CheckRefused):
            body["check"] = err.check
    if code and phone.effect:
        body["effect"] = phone.effect
    emit(body, "--json" in argv)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
