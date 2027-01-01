"""Operator tests use temporary certificates, synthetic frames and a fake IdP."""

import base64
import hashlib
import http.client
import json
import os
import ssl
import struct
import subprocess
import threading
import time
import urllib.parse
import zlib
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, call

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PHONE = ROOT / "workloads/android"
SESSION = ROOT / "scripts/android-session.sh"
TAB = "a" * 32
HOME_IP = "221.124.77.37"


@pytest.fixture
def view(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PHONE))
    import viewer

    monkeypatch.setattr(viewer.phone, "STATE", tmp_path)
    monkeypatch.setattr(viewer.phone, "WEB", tmp_path / "web")
    monkeypatch.setattr(viewer.phone, "SETUP", tmp_path / "socket")
    viewer.phone.WEB.mkdir()
    monkeypatch.setattr(viewer, "session", viewer.Session())
    monkeypatch.setattr(viewer, "TLS", tmp_path)
    monkeypatch.setattr(viewer.phone, "adb", Mock(return_value=b""))
    monkeypatch.setattr(
        viewer,
        "request_auth",
        Mock(side_effect=AssertionError("Unexpected network call")),
    )
    return viewer


def begin(view):
    assert view.phone.dispatch(["operator"]) == {
        "private": True,
        "operator_requested": True,
    }
    nonce, url = view.session.begin()
    params = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert params["response_mode"] == ["form_post"]
    assert params["redirect_uri"] == [view.CALLBACK]
    assert params["code_challenge_method"] == ["S256"]
    assert params["client_id"] == ["android-operator"]
    return nonce, urllib.parse.urlencode(
        {"state": params["state"][0], "code": "sample"}
    ).encode()


def grant(view, monkeypatch):
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    assert owner != nonce
    view.session.action(owner, TAB, ["connect"])
    return owner


def prepare_handoff(view, owner, tab=TAB):
    result = view.session.action(owner, tab, ["prepare-resume"])
    return ["resume", result["confirmation"]]


def test_separate_oidc_binding_only_names_the_operator():
    base = ROOT / "platform/authentik"
    config = yaml.safe_load((base / "android-blueprints.yaml").read_text())
    assert (
        "android-blueprints.yaml"
        in yaml.safe_load((base / "kustomization.yaml").read_text())["resources"]
    )
    mounts = yaml.safe_load((ROOT / "apps/authentik.yaml").read_text())["spec"][
        "source"
    ]["helm"]["valuesObject"]["blueprints"]["configMaps"]
    assert mounts.count(config["metadata"]["name"]) == 1
    blueprint = config["data"]["android-sso.yaml"]
    assert "svc-t3-agent" not in blueprint

    class Blueprint(yaml.SafeLoader):
        pass

    def find(loader, node):
        assert isinstance(node, yaml.SequenceNode)
        return loader.construct_sequence(node, deep=True)

    def key(loader, node):
        assert isinstance(node, yaml.ScalarNode)
        return loader.construct_scalar(node)

    Blueprint.add_constructor("!Find", find)
    Blueprint.add_constructor("!KeyOf", key)
    group, client, app, policy = yaml.load(blueprint, Loader=Blueprint)["entries"]
    assert group["identifiers"] == {"name": "android-operators"}
    assert group["attrs"] == {
        "users": [["authentik_core.user", ["username", "akadmin"]]]
    }
    assert client["attrs"]["client_type"] == "public"
    assert client["attrs"]["client_id"] == "android-operator"
    assert client["attrs"]["grant_types"] == ["authorization_code"]
    assert client["attrs"]["redirect_uris"] == [
        {
            "matching_mode": "strict",
            "url": "https://android.dummysui.monster/auth/callback",
            "redirect_uri_type": "authorization",
        }
    ]
    assert app["attrs"]["provider"] == client["id"]
    assert app["attrs"]["policy_engine_mode"] == "all"
    assert policy["identifiers"] == {
        "target": app["id"],
        "group": group["id"],
        "order": 10,
    }
    assert policy["attrs"]["enabled"] and not policy["attrs"]["failure_result"]


@pytest.mark.parametrize("cmd", ["login", "web", "pause", "resume", "check"])
def test_t3_never_needs_adb_desktop_kubectl_or_resume_privilege(tmp_path, cmd):
    home = tmp_path / ".local/share/t3-android"
    binary = home / "venv/bin/python"
    binary.parent.mkdir(parents=True)
    (home / "android_mcp.py").touch()
    binary.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$HOME/argv"\nexit "$CODE"\n')
    binary.chmod(0o700)
    env = {
        "HOME": str(tmp_path),
        "KUBERNETES_SERVICE_HOST": "example.test",
        "PATH": str(tmp_path),
    }
    for code in (1, 0):
        proc = subprocess.run(
            ["/bin/bash", str(SESSION), cmd],
            check=False,
            env={**env, "CODE": str(code)},
            timeout=4,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == code
        assert (tmp_path / "argv").read_text().splitlines() == [
            "-I",
            str(home / "android_mcp.py"),
            {"pause": "pause", "check": "operator-check"}.get(cmd, "operator"),
        ]
        assert ("https://android.dummysui.monster/" in proc.stdout) == (
            cmd not in {"pause", "check"} and code == 0
        )
        assert "Missing adb" not in proc.stderr


def test_pending_request_cannot_authorize_or_overlap_desktop(view, monkeypatch):
    phone = view.phone
    with pytest.raises(view.Denied):
        view.session.begin()
    nonce, data = begin(view)
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data + b"&state=another")
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, b"state=wrong&code=sample")
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data)
    nonce, data = begin(view)
    marker = phone.WEB / "pending"
    os.utime(marker, (time.time() - 301,) * 2)
    assert not view.pending()
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data)
    nonce, data = begin(view)
    phone.dispatch(["pause"])
    assert not view.pending()
    phone.dispatch(["operator"])
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data)
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", lambda *_: phone.private_mode("begin-login"))
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data)
    with pytest.raises(phone.Refused, match="desktop"):
        phone.dispatch(["operator"])
    phone.adb.assert_not_called()
    phone.private_mode("end-login")
    assert phone.dispatch(["status"]) == {"private": True}
    assert not view.pending()


@pytest.mark.parametrize(
    "user,groups,ok",
    [
        ("svc-t3-agent", ["android-operators"], False),
        ("akadmin", ["homelab-admins"], False),
        ("akadmin", "android-operators", False),
        ("akadmin", ["android-operators"], True),
    ],
)
def test_pkce_uses_provider_profile_and_does_not_trust_forwarded_identity(
    view, user, groups, ok
):
    nonce, form = begin(view)
    token = "synthetic" * 6
    view.request_auth.side_effect = [
        {"access_token": token, "token_type": "Bearer"},
        {"sub": "opaque", "preferred_username": user, "groups": groups},
    ]
    verifier = view.session.flows[nonce][-1]
    if ok:
        view.session.authenticate(nonce, form)
    else:
        with pytest.raises(view.Denied):
            view.session.authenticate(nonce, form)
        assert not view.session.owner
    first, second = view.request_auth.call_args_list
    assert first.args[:2] == ("POST", "token/")
    assert urllib.parse.parse_qs(first.args[3]) == {
        "code_verifier": [verifier],
        "code": ["sample"],
        "redirect_uri": [view.CALLBACK],
        "client_id": [view.CLIENT],
        "grant_type": ["authorization_code"],
    }
    assert second == call("GET", "userinfo/", {"Authorization": "Bearer " + token})
    assert view.phone.dispatch(["status"]) == {"private": True}
    view.phone.adb.assert_not_called()


def test_only_the_owner_can_act_and_consent_from_the_launcher(view, monkeypatch):
    phone = view.phone
    owner = grant(view, monkeypatch)
    assert not view.pending()
    for command in (
        ["resume"],
        ["screen"],
        ["ui"],
        ["tap", 10, 10],
        ["store"],
        ["install"],
        ["text", "hello"],
    ):
        with pytest.raises(phone.Refused, match="Private mode"):
            phone.dispatch(command)
    for desktop in ("resume", "begin-login"):
        with pytest.raises(SystemExit, match="active"):
            phone.private_mode(desktop)
    phone.adb.reset_mock()
    invalid: object
    for invalid in (
        ["text", "hello"],
        ["exec-out", "whoami"],
        ["tap", True, 5],
        ["swipe", 0, 0, 1, 1, 3001],
        ["shell"],
        ["screen"],
        [],
        {},
    ):
        with pytest.raises((view.Denied, phone.Refused)):
            view.session.action(owner, TAB, invalid)
    for cookie, tab in (("bad", TAB), (owner, "b" * 32)):
        with pytest.raises(view.Denied):
            view.session.action(cookie, tab, ["resume"])
    with view.session.streaming, pytest.raises(view.Denied):
        view.session.action(owner, "b" * 32, ["connect"])
    phone.adb.assert_not_called()
    assert view.session.action(owner, TAB, ["tap", 2, 3]) == {"ok": True}
    phone.adb.assert_called_once_with("shell", "input", "tap", "2", "3")
    monkeypatch.setattr(view.time, "sleep", Mock())
    monkeypatch.setattr(
        phone, "foreground", Mock(return_value="com.google.android.gms/.Login")
    )
    confirm = prepare_handoff(view, owner)
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, confirm)
    phone.foreground.assert_called()
    assert phone.dispatch(["status"]) == {"private": True}
    phone.foreground.side_effect = [
        phone.Refused("No focused window"),
        "com.google.android.apps.nexuslauncher/.Main",
    ]
    assert view.session.action(owner, TAB, prepare_handoff(view, owner)) == {
        "private": False
    }
    assert not (phone.STATE / "private").exists()
    assert not (phone.WEB / "active").exists()
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["tap", 2, 3])


def test_login_just_before_expiry_still_requires_fresh_browser_auth(view, monkeypatch):
    owner = grant(view, monkeypatch)
    view.session.idle = 0
    assert view.phone.dispatch(["operator"])["operator_requested"]
    nonce, url = view.session.begin()
    assert nonce != owner and url.startswith("https://" + view.AUTH + "/")
    assert not view.session.owner
    assert view.phone.dispatch(["status"]) == {"private": True}
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["resume"])


@pytest.mark.parametrize("how", ["close", "idle", "absolute", "restart"])
def test_any_interruption_or_close_keeps_mcp_locked(view, monkeypatch, how):
    owner = grant(view, monkeypatch)
    if how == "close":
        assert view.phone.dispatch(["operator"])["operator_requested"]
        assert view.session.action(owner, TAB, ["close"]) == {"private": True}
    elif how == "restart":
        view.Session().finish()
    else:
        setattr(view.session, "idle" if how == "idle" else "expires", 0)
        view.session.expire()
    assert view.phone.dispatch(["status"]) == {"private": True}
    assert not view.pending() and not (view.phone.WEB / "active").exists()
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["resume"])


@pytest.fixture
def https(view):
    subprocess.run(
        [
            "openssl",
            "req",
            "-new",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-noenc",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            "tls.key",
            "-out",
            "tls.crt",
        ],
        cwd=view.TLS,
        check=True,
        capture_output=True,
    )
    ctx = ssl.create_default_context(cafile=str(view.TLS / "tls.crt"))
    with view.Server(("127.0.0.1", 0), view.Viewer) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()

        def send(path="/", method="GET", body=None, cookie="", **headers):
            conn = http.client.HTTPSConnection(
                "127.0.0.1", server.server_port, timeout=5, context=ctx
            )
            params = {
                "Host": view.HOST,
                "CF-Connecting-IP": HOME_IP,
                "Origin": view.ORIGIN,
                "X-Android-Operator": "1",
                "Content-Type": "application/json",
                "X-Android-Tab": TAB,
                **headers,
            }
            if cookie:
                params["Cookie"] = cookie
            try:
                conn.request(method, path, headers=params, body=body)
                response = conn.getresponse()
                return response.status, response.headers, response.read()
            finally:
                conn.close()

        try:
            yield send
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_preflight_validates_the_trusted_issuer_without_starting_login(view, https):
    base = f"https://{view.AUTH}/application/o/"
    view.request_auth.side_effect = None
    view.request_auth.return_value = {
        "issuer": base + "android-operator/",
        "authorization_endpoint": base + "authorize/",
        "token_endpoint": base + "token/",
        "userinfo_endpoint": base + "userinfo/",
    }
    status, headers, body = https(method="HEAD")
    assert status == 204 and headers["X-Android-Viewer"] == "ready" and not body
    assert "Set-Cookie" not in headers and not view.pending() and not view.session.flows
    view.request_auth.assert_called_once_with(
        "GET", "android-operator/.well-known/openid-configuration", {}
    )
    view.request_auth.return_value["issuer"] = "https://other.invalid/"
    assert https(method="HEAD")[0] == 403
    view.phone.adb.assert_not_called()


def test_authenticated_handoff_needs_no_screen_or_wake(view, https, monkeypatch):
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    cookie = f"{view.COOKIE}={owner}"
    monkeypatch.setattr(view.time, "sleep", Mock())
    monkeypatch.setattr(
        view.phone, "foreground", Mock(return_value="com.android.launcher3/.Launcher")
    )
    deadlines = view.session.idle, view.session.expires

    def post(command, identity=cookie, **headers):
        return https(
            "/action", "POST", json.dumps(command).encode(), identity, **headers
        )

    start = ["prepare-resume"]
    assert post(start, "")[0] == 403
    assert post(start, Origin="https://other.invalid")[0] == 403
    assert post(start, **{"X-Android-Operator": "0"})[0] == 403
    assert post(start + ["unexpected"])[0] == 403
    assert post(["resume"])[0] == 403
    assert post(["resume", "x" * 32])[0] == 403
    status, headers, body = post(start)
    assert status == 200 and "no-store" in headers["Cache-Control"]
    confirm = ["resume", json.loads(body)["confirmation"]]
    assert post(confirm, "")[0] == 403
    assert post(confirm, **{"X-Android-Tab": "b" * 32})[0] == 403
    assert post(start, **{"X-Android-Tab": "b" * 32})[0] == 403
    assert post(["connect"], **{"X-Android-Tab": "b" * 32})[0] == 403
    assert post(["yuu"])[0] == 403
    assert https("/video", "POST", b"[]", cookie)[0] == 403
    assert view.phone.dispatch(["status"]) == {"private": True}
    assert (view.session.idle, view.session.expires) == deadlines
    view.phone.adb.assert_not_called()

    status, _, body = post(confirm)
    assert status == 200 and json.loads(body) == {"private": False}
    assert post(confirm)[0] == 403
    view.phone.adb.assert_called_once_with("shell", "input", "keyevent", "KEYCODE_HOME")
    assert not view.session.owner and not (view.phone.STATE / "private").exists()


@pytest.mark.parametrize(
    "event", ["close", "timeout", "idle", "pause", "new", "cancel"]
)
def test_handoff_cannot_be_replayed_after_a_change(view, monkeypatch, event):
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    now = time.monotonic()
    monkeypatch.setattr(view.time, "monotonic", lambda: now)
    cmd = prepare_handoff(view, owner)
    if event == "close":
        assert view.session.action(owner, TAB, ["close"]) == {"private": True}
    elif event == "timeout":
        now += 61
    elif event == "idle":
        view.session.idle = now
    elif event == "pause":
        view.phone.dispatch(["pause"])
    elif event == "new":
        prepare_handoff(view, owner)
    elif event == "cancel":
        assert view.session.action(owner, TAB, ["cancel-resume", cmd[1]]) == {
            "cancelled": True
        }
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, cmd)
    view.phone.adb.assert_not_called()
    assert view.phone.dispatch(["status"]) == {"private": True}


@pytest.mark.parametrize("failed_wake", [True, False])
def test_new_owner_tab_recovers_without_wake_or_capture(view, monkeypatch, failed_wake):
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    if failed_wake:
        view.phone.adb.side_effect = view.phone.Refused()
        with pytest.raises(view.phone.Refused):
            view.session.action(owner, TAB, ["connect"])
        assert not view.session.tab
        view.phone.adb.side_effect = None
    else:
        view.session.action(owner, TAB, ["connect"])
        with view.session.streaming:
            for cmd in (["close"], ["prepare-resume"]):
                with pytest.raises(view.Denied):
                    view.session.action(owner, "b" * 32, cmd)
    view.phone.adb.reset_mock()
    deadlines = view.session.idle, view.session.expires
    cmd = prepare_handoff(view, owner, "b" * 32)
    assert not view.session.tab
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["cancel-resume", cmd[1]])
    assert view.session.action(owner, "b" * 32, ["cancel-resume", cmd[1]]) == {
        "cancelled": True
    }
    assert not (view.phone.WEB / "confirming").exists()
    assert (view.session.idle, view.session.expires) == deadlines
    assert view.session.action(owner, "c" * 32, ["close"]) == {"private": True}
    view.phone.adb.assert_not_called()


def test_late_display_and_cancel_cannot_override_new_consent(view, monkeypatch):
    owner = grant(view, monkeypatch)
    view.phone.adb.reset_mock()
    first = prepare_handoff(view, owner)
    second = prepare_handoff(view, owner)
    for late in (["connect"], ["yuu"], ["tap", 1, 2], ["cancel-resume", first[1]]):
        with pytest.raises(view.Denied):
            view.session.action(owner, TAB, late)
    with pytest.raises(view.Denied):
        view.Viewer.send_event(Mock(), owner, b"stale video")
    view.phone.adb.assert_not_called()
    monkeypatch.setattr(view.time, "sleep", Mock())
    monkeypatch.setattr(
        view.phone, "foreground", Mock(return_value="com.android.launcher3/.Launcher")
    )
    assert view.session.action(owner, TAB, second) == {"private": False}
    view.phone.adb.assert_called_once_with("shell", "input", "keyevent", "KEYCODE_HOME")


def test_owner_can_cancel_and_exit_as_their_capture_drains(view, monkeypatch):
    owner = grant(view, monkeypatch)
    view.phone.adb.reset_mock()
    with view.session.streaming:
        for _ in range(2):
            cmd = prepare_handoff(view, owner)
            view.session.action(owner, TAB, ["cancel-resume", cmd[1]])
            for other in (["prepare-resume"], ["close"], ["connect"]):
                with pytest.raises(view.Denied):
                    view.session.action(owner, "b" * 32, other)
            for stale in (["tap", 1, 2], ["yuu"]):
                with pytest.raises(view.Denied):
                    view.session.action(owner, TAB, stale)
            assert view.session.action(owner, TAB, ["ready"]) == {"ready": False}
        assert view.session.action(owner, TAB, ["close"]) == {"private": True}
    view.phone.adb.assert_not_called()


def test_consent_expiring_during_consumption_never_sends_home(view, monkeypatch):
    owner = grant(view, monkeypatch)
    view.phone.adb.reset_mock()
    command = prepare_handoff(view, owner)
    expiry = view.session.handoff.expires
    discard = view.session.discard_handoff

    def consume():
        discard()
        monkeypatch.setattr(view.time, "monotonic", lambda: expiry)

    monkeypatch.setattr(view.session, "discard_handoff", consume)
    monkeypatch.setattr(view.time, "sleep", Mock())
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, command)
    assert view.phone.dispatch(["status"]) == {"private": True}
    view.phone.adb.assert_not_called()


@pytest.mark.parametrize("event", ["active", "private", "io-error"])
def test_deadline_crossed_while_closing_cannot_grant_control(view, monkeypatch, event):
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    expiry = view.session.handoff.expires
    unlink = Path.unlink

    def unlink_slowly(path, **kwargs):
        unlink(path, **kwargs)
        if path == view.phone.STATE / "private":
            assert (view.phone.WEB / "active").exists()
            assert view.phone.dispatch(["status"]) == {"private": True}
            if event == "io-error":
                raise OSError("test failure after unlink")
        if path.name == event:
            monkeypatch.setattr(view.time, "monotonic", lambda: expiry)

    monkeypatch.setattr(Path, "unlink", unlink_slowly)
    monkeypatch.setattr(view.time, "sleep", Mock())
    monkeypatch.setattr(
        view.phone, "foreground", Mock(return_value="com.android.launcher3/.Launcher")
    )
    with pytest.raises(OSError if event == "io-error" else view.Denied):
        view.session.action(owner, TAB, command)
    assert not view.session.owner
    assert (view.phone.STATE / "private").exists()
    assert not (view.phone.WEB / "active").exists()
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_handoff_cannot_be_committed_by_slow_final_unlink(view, monkeypatch):
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    expiry = view.session.handoff.expires
    gate = view.phone.STATE / "releasing"
    unlink = Path.unlink

    def stall(path, **kwargs):
        if path == gate:
            monkeypatch.setattr(view.time, "monotonic", lambda: expiry)
        unlink(path, **kwargs)

    with monkeypatch.context() as slow:
        slow.setattr(Path, "unlink", stall)
        slow.setattr(view.time, "sleep", Mock())
        slow.setattr(
            view.phone,
            "foreground",
            Mock(return_value="com.android.launcher3/.Launcher"),
        )
        assert view.session.action(owner, TAB, command) == {"private": False}
        assert view.time.monotonic() < expiry
    # The controller can consume a committed grant after expiry. Only the
    # decision itself must fit inside the authenticated consent interval.
    assert gate.read_bytes() == b"\x01"
    monkeypatch.setattr(view.time, "monotonic", lambda: expiry + 1)
    monkeypatch.setattr(view.phone, "phone_health", Mock(return_value={"ok": True}))
    assert view.phone.dispatch(["health"]) == {"ok": True}
    assert not gate.exists()


@pytest.mark.parametrize("data", [b"", b"\0", b"\x01\x01", b"unrecognized"])
def test_incomplete_release_never_allows_agent_input(view, data):
    gate = view.phone.STATE / "releasing"
    gate.write_bytes(data)
    assert view.phone.dispatch(["status"]) == {"private": True}
    with pytest.raises(view.phone.Refused):
        view.phone.dispatch(["yuu"])
    view.phone.adb.assert_not_called()
    assert gate.exists()


def test_slow_release_preparation_keeps_phone_private(view, monkeypatch):
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    expiry = view.session.handoff.expires
    gate = view.phone.STATE / "releasing"
    monkeypatch.setattr(view.time, "sleep", Mock())
    monkeypatch.setattr(
        view.phone, "foreground", Mock(return_value="com.android.launcher3/.Launcher")
    )

    def stall(_fd):
        assert gate.read_bytes() == b"\0"
        assert view.phone.dispatch(["status"]) == {"private": True}
        monkeypatch.setattr(view.time, "monotonic", lambda: expiry)

    monkeypatch.setattr(view.os, "fsync", stall)
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, command)
    assert view.phone.dispatch(["status"]) == {"private": True}
    assert (view.phone.STATE / "private").exists()


@pytest.mark.parametrize("command", ["pause", "operator"])
def test_new_pause_cancels_unconsumed_grant(view, command):
    gate = view.phone.STATE / "releasing"
    gate.write_bytes(b"\x01")
    assert view.phone.dispatch([command])["private"]
    assert not gate.exists()
    assert view.phone.dispatch(["status"]) == {"private": True}
    view.phone.adb.assert_not_called()


def test_fresh_authenticated_operator_recovers_failed_release_creation(
    view, monkeypatch
):
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    phone = view.phone
    gate = phone.STATE / "releasing"
    active = phone.WEB / "active"
    real_open = os.open

    def full(path, *args, **kwargs):
        if path == gate:
            raise OSError("no space for release")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(view.os, "open", full)
        fault.setattr(view.time, "sleep", Mock())
        fault.setattr(
            phone, "foreground", Mock(return_value="com.android.launcher3/.Launcher")
        )
        with pytest.raises(OSError, match="no space"):
            view.session.action(owner, TAB, command)
    assert not view.session.owner and not active.exists()
    assert phone.dispatch(["status"]) == {"private": True}
    phone.adb.reset_mock()
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, command)
    # Even if the tmpfs cleanup also failed, only a new verified operator
    # can reclaim the orphaned marker. An invalid login cannot clear it.
    active.touch(mode=0o600)
    nonce, data = begin(view)
    view.authorize.side_effect = view.Denied
    with pytest.raises(view.Denied):
        view.session.authenticate(nonce, data)
    assert active.exists() and not view.session.owner
    nonce, data = begin(view)
    view.authorize.side_effect = None
    new_owner = view.session.authenticate(nonce, data)
    assert new_owner != owner and active.exists()
    assert phone.dispatch(["status"]) == {"private": True}
    with pytest.raises(view.Denied):
        view.session.action(new_owner, TAB, command)
    assert view.session.action(new_owner, TAB, ["close"]) == {"private": True}
    assert not active.exists()
    phone.adb.assert_not_called()


def test_failed_release_and_rollback_remain_private_across_restart(view, monkeypatch):
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    expiry = view.session.handoff.expires
    unlink, touch, replace = Path.unlink, Path.touch, Path.replace
    private = view.phone.STATE / "private"
    active = view.phone.WEB / "active"

    def stall(path, **kwargs):
        unlink(path, **kwargs)
        if path == active:
            monkeypatch.setattr(view.time, "monotonic", lambda: expiry)

    def fail_touch(path, **kwargs):
        if path == private and not active.exists():
            raise OSError("test persistent storage failure")
        return touch(path, **kwargs)

    def fail_replace(path, target):
        if target == private:
            raise OSError("test persistent storage failure")
        return replace(path, target)

    with monkeypatch.context() as slow:
        slow.setattr(Path, "unlink", stall)
        slow.setattr(Path, "touch", fail_touch)
        slow.setattr(Path, "replace", fail_replace)
        slow.setattr(view.time, "sleep", Mock())
        slow.setattr(
            view.phone,
            "foreground",
            Mock(return_value="com.android.launcher3/.Launcher"),
        )
        with pytest.raises(OSError):
            view.session.action(owner, TAB, command)
    view.phone.adb.reset_mock()
    view.session = view.Session()
    assert view.phone.dispatch(["status"]) == {"private": True}
    with pytest.raises(view.phone.Refused):
        view.phone.dispatch(["yuu"])
    view.phone.adb.assert_not_called()
    assert view.phone.dispatch(["pause"]) == {"private": True}
    assert private.exists() and not (view.phone.STATE / "releasing").exists()


@pytest.mark.parametrize("event", ["adb", "timeout", "idle", "absolute"])
def test_interrupted_handoff_keeps_phone_private_and_consumes_consent(
    view, monkeypatch, event
):
    owner = grant(view, monkeypatch)
    view.phone.adb.reset_mock()
    now = time.monotonic()
    monkeypatch.setattr(view.time, "monotonic", lambda: now)
    monkeypatch.setattr(view.time, "sleep", Mock())

    def focused():
        nonlocal now
        if event == "timeout":
            now += 61
        elif event == "idle":
            now += 2
        elif event == "absolute":
            view.session.expires = now
        return "com.android.launcher3/.Launcher"

    monkeypatch.setattr(view.phone, "foreground", focused)
    if event == "adb":
        view.phone.adb.side_effect = view.phone.Refused()
    view.session.idle = now + 1
    command = prepare_handoff(view, owner)
    with pytest.raises((view.Denied, view.phone.Refused)):
        view.session.action(owner, TAB, command)
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, command)
    view.phone.adb.assert_called_once_with("shell", "input", "keyevent", "KEYCODE_HOME")
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_reconnect_probe_is_owner_only_read_only_and_cannot_extend_idle(
    view, https, monkeypatch
):
    cookie = f"{view.COOKIE}={grant(view, monkeypatch)}"
    adb = view.phone.adb
    adb.reset_mock()
    idle, expires = view.session.idle, view.session.expires

    def probe(owner=cookie, data=b'["ready"]', **headers):
        return https("/action", "POST", data, owner, **headers)

    assert probe("")[0] == 403
    assert probe(**{"X-Android-Tab": "b" * 32})[0] == 403
    assert probe(Origin="https://other.invalid")[0] == 403
    assert probe(data=b'["ready","wake"]')[0] == 403
    with view.session.streaming:
        assert probe()[2] == b'{"ready": false}'
    adb.assert_not_called()
    adb.side_effect = [view.phone.Refused(), b"0\n", b"1\n"]
    assert probe()[0] == 503
    assert probe()[2] == b'{"ready": false}'
    status, headers, body = probe()
    assert status == 200 and body == b'{"ready": true}'
    assert "no-store" in headers["Cache-Control"] and "Set-Cookie" not in headers
    assert (
        adb.call_args_list
        == [call("shell", "getprop", "sys.boot_completed", timeout=3)] * 3
    )
    assert (view.session.idle, view.session.expires) == (idle, expires)
    assert view.session.tab == TAB
    view.session.idle = 0
    assert probe()[0] == 403
    assert adb.call_count == 3
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_reconnecting_and_failed_wakes_do_not_extend_the_session(view, monkeypatch):
    owner = grant(view, monkeypatch)
    view.session.idle -= 50
    before = (view.session.idle, view.session.expires)
    assert view.session.action(owner, TAB, ["connect"]) == {"yuu": False}
    assert (view.session.idle, view.session.expires) == before
    view.phone.adb.side_effect = view.phone.Refused()
    with pytest.raises(view.phone.Refused):
        view.session.action(owner, TAB, ["connect"])
    assert (view.session.idle, view.session.expires) == before
    view.phone.adb.side_effect = None
    view.session.action(owner, TAB, ["tap", 1, 1])
    assert view.session.idle > before[0] and view.session.expires == before[1]

    def expire_during_wake(_package):
        view.session.idle = 0
        return True

    monkeypatch.setattr(view.phone, "installed", expire_during_wake)
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["connect"])
    assert not view.session.owner
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_video_write_timeout_releases_lock_and_respects_revocation(view, monkeypatch):
    owner = grant(view, monkeypatch)
    viewer = Mock()
    viewer.connection.gettimeout.return_value = 8
    viewer.wfile.write.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        view.Viewer.send_event(viewer, owner, b"event")
    assert 0 < view.WRITE_TIMEOUT <= 1
    assert viewer.connection.settimeout.call_args_list == [
        call(view.WRITE_TIMEOUT),
        call(8),
    ]
    assert view.phone.dispatch(["status"]) == {"private": True}
    with view.phone.locked():
        view.session.action(owner, TAB, ["close"])
    with pytest.raises(view.Denied):
        view.Viewer.send_event(viewer, owner, b"cancelled")
    viewer.wfile.write.assert_called_once_with(b"event")


def test_stale_pixels_are_discarded_after_waiting_for_device_lock(view, monkeypatch):
    owner = grant(view, monkeypatch)
    viewer = Mock()
    clock = Mock()
    now = time.monotonic()
    clock.monotonic.return_value = now
    monkeypatch.setattr(view, "time", clock)
    lock = view.phone.locked

    @contextmanager
    def delayed():
        with lock():
            clock.monotonic.return_value = now + 40
            yield

    monkeypatch.setattr(view.phone, "locked", delayed)
    assert not view.Viewer.send_event(viewer, owner, b"data:late\n\n", until=now + 5)
    viewer.wfile.write.assert_not_called()


def test_video_checks_android_exit_after_a_slow_action(view, tmp_path, monkeypatch):
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.respond = Mock()
    clock = Mock()
    clock.monotonic.return_value = 0.0
    monkeypatch.setattr(view, "time", clock)
    fixture = tmp_path / "synthetic.rgb"
    fixture.write_bytes(view.HEADER + bytes(view.FRAME))

    @contextmanager
    def capture(cookie, action):
        assert action == view.CAPTURE_COMMAND
        with fixture.open("rb") as data:
            proc = Mock(stdout=data)
            proc.wait.return_value = 124
            yield proc

    def write(cookie, event, **options):
        if event.startswith(b"data:"):
            clock.monotonic.return_value = view.CAPTURE_SECONDS + 45
        return True

    send = Mock(side_effect=write)
    monkeypatch.setattr(viewer, "capture", capture)
    monkeypatch.setattr(viewer, "send_event", send)
    viewer.video("owner")
    assert send.call_args == call("owner", b": capture-expired\n\n")


def test_snapshot_scales_opaque_pixels_and_validates_geometry(view):
    source = bytearray(struct.pack("<4I", 720, 1280, 1, 1))
    for y in range(1280):
        source.extend(
            bytes(
                (
                    y % 256,
                    1,
                    2,
                    255,
                    y % 256,
                    3,
                    4,
                    255,
                    y % 256,
                    5,
                    6,
                    255,
                    y % 256,
                    7,
                    8,
                    255,
                )
            )
            * 180
        )
    frame = view.display_rgb(source)
    assert len(frame) == view.FRAME
    assert frame[:9] == bytes((0, 1, 2, 0, 5, 6, 0, 7, 8))
    assert frame[540 * 3 : 540 * 3 + 3] == bytes((2, 1, 2))
    assert frame[-3:] == bytes((255, 7, 8))
    for bad in (source[:-1], source + b"x", bytearray(view.RAW_SIZE)):
        with pytest.raises(view.Denied):
            view.display_rgb(bad)


@pytest.mark.parametrize("output", ["silent", "during_heartbeat", "partial", "eof"])
def test_snapshot_switch_requires_two_seconds_of_silence(
    view, tmp_path, monkeypatch, output
):
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.respond = Mock()
    viewer.snapshots = Mock()
    now = 0.0
    ready = output in ("partial", "eof")
    clock = Mock()
    clock.monotonic.side_effect = lambda: now
    monkeypatch.setattr(view, "time", clock)
    fixture = tmp_path / "synthetic.rgb"
    data = view.HEADER + bytes(view.FRAME)
    fixture.write_bytes({"partial": data[:8], "eof": b""}.get(output, data))

    @contextmanager
    def capture(cookie, action):
        assert action == view.CAPTURE_COMMAND
        with fixture.open("rb") as stream:
            proc = Mock(stdout=stream)
            proc.poll.return_value = None
            yield proc
            viewer.snapshots.assert_not_called()

    def select_input(fds, write, errors, timeout):
        nonlocal now
        if ready and (output != "partial" or now >= 3 or now == 0):
            now += 0.01
            return fds, [], []
        now += timeout
        assert now <= 7
        return [], [], []

    def send(cookie, event, **options):
        nonlocal ready
        if output == "during_heartbeat" and event == b": live\n\n":
            ready = True
        return True

    monkeypatch.setattr(viewer, "capture", capture)
    monkeypatch.setattr(view.select, "select", select_input)
    viewer.send_event = Mock(side_effect=send)
    viewer.video("owner")
    frames = [
        c.args[1]
        for c in viewer.send_event.call_args_list
        if c.args[1].startswith(b"data:")
    ]
    assert len(frames) == int(output == "during_heartbeat")
    if output == "silent":
        assert now == pytest.approx(2)
        viewer.snapshots.assert_called_once_with("owner", view.CAPTURE_SECONDS)
    else:
        viewer.snapshots.assert_not_called()


def test_snapshot_pacing_tracks_input_without_extending_ownership(view, monkeypatch):
    owner = grant(view, monkeypatch)
    start = time.monotonic()
    view.session.idle = start + view.IDLE - 30
    original = view.session.idle, view.session.expires
    assert view.snapshot_delay(start, 1024) == 1 / 4
    assert view.session.action(owner, TAB, ["connect"]) == {"yuu": False}
    assert view.snapshot_delay(start, 1024) == 1 / 4
    assert (view.session.idle, view.session.expires) == original
    view.session.action(owner, TAB, ["tap", 100, 200])
    after_input = view.session.idle, view.session.expires
    touched = view.session.idle - view.IDLE
    assert view.snapshot_delay(touched, 1024) == 1 / 6
    assert view.snapshot_delay(touched + 2.9, 1024) == 1 / 6
    assert view.snapshot_delay(touched + 3, 1024) == 1 / 4
    assert view.snapshot_delay(touched, 2_000_000) == 0.5
    assert view.snapshot_delay(touched + 4, 2_000_000) == 0.5
    assert (view.session.idle, view.session.expires) == after_input


@pytest.mark.parametrize(
    ("idle_for", "compressed", "interval", "revoke"),
    [
        (30, 60, 1 / 4, False),
        (0, 60, 1 / 6, False),
        (0, 1_500_000, 0.5, False),
        (0, 60, 1 / 6, True),
    ],
)
def test_slow_snapshot_cannot_bunch_the_next_write(
    view, tmp_path, monkeypatch, idle_for, compressed, interval, revoke
):
    owner = grant(view, monkeypatch)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.wfile = Mock()
    start = now = time.monotonic()
    view.session.idle = start + view.IDLE - idle_for
    clock = Mock()
    clock.monotonic.side_effect = lambda: now
    deadline = start + 0.4 + interval + 0.47
    tap_at = start + 0.4 + interval - 0.075
    captured = []

    def advance(seconds):
        nonlocal now
        assert seconds >= 0
        end = now + seconds
        if now < tap_at <= end:
            now = tap_at
            with view.phone.locked():
                view.session.action(owner, TAB, ["tap", 100, 200])
        now = end

    def sleep(seconds):
        advance(seconds)
        if revoke and len(captured) == 2 and seconds > 0:
            with view.phone.locked():
                view.session.action(owner, TAB, ["close"])

    clock.sleep.side_effect = sleep
    monkeypatch.setattr(view, "time", clock)
    fixture = tmp_path / "synthetic.rgb"
    fixture.write_bytes(struct.pack("<4I", 720, 1280, 1, 1) + bytes(view.RAW_SIZE - 16))
    latencies = iter((0.4, 0.02))

    @contextmanager
    def capture(cookie, action):
        assert cookie == owner and action == "screencap"
        captured.append(now)
        advance(next(latencies))
        with fixture.open("rb") as stream:
            proc = Mock(stdout=stream)
            proc.wait.return_value = 0
            yield proc

    monkeypatch.setattr(viewer, "capture", capture)
    monkeypatch.setattr(view.zlib, "compress", lambda *_: bytes(compressed))
    arrivals = []

    def write(event):
        if event.startswith(b"data:"):
            arrivals.append(now - start)

    viewer.wfile.write.side_effect = write
    if revoke:
        with pytest.raises(view.Denied):
            viewer.snapshots(owner, deadline)
        assert arrivals == pytest.approx([0.4])
        assert view.phone.dispatch(["status"]) == {"private": True}
        return
    viewer.snapshots(owner, deadline)
    assert arrivals == pytest.approx([0.4, 0.4 + interval])
    assert captured[1] >= tap_at
    assert view.session.idle == pytest.approx(tap_at + view.IDLE, rel=0, abs=1e-6)
    viewer.wfile.write.assert_called_with(b": capture-expired\n\n")


def test_empty_stream_uses_owner_only_captures_until_revocation(view, monkeypatch):
    owner = grant(view, monkeypatch)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.respond = Mock()
    viewer.wfile = Mock()
    monkeypatch.setattr(view, "FIRST_FRAME_TIMEOUT", 0)
    start = subprocess.Popen
    commands = []
    frames = []

    def stub(cmd, **kwargs):
        commands.append(cmd)
        if len(commands) == 1:
            assert cmd[-1] == view.CAPTURE_COMMAND
            code = "import time; time.sleep(8)"
        else:
            assert len(commands) == 2 and cmd[-3:] == ["shell", "-T", "screencap"]
            header = struct.pack("<4I", 720, 1280, 1, 1)
            code = f"import sys; sys.stdout.buffer.write({header!r} + bytes([9, 8, 7, 255])*720*1280)"
        return start(["python3", "-I", "-S", "-c", code], **kwargs)

    def receive(blob):
        if blob.startswith(b"data:"):
            frames.append(zlib.decompress(base64.b64decode(blob[5:])))
            # send_event holds the operator lock through the last write.
            view.session.action(owner, TAB, ["close"])

    viewer.wfile.write.side_effect = receive
    monkeypatch.setattr(view.subprocess, "Popen", stub)
    with pytest.raises(view.Denied):
        viewer.video("invalid")
    assert not commands
    with pytest.raises(view.Denied):
        viewer.video(owner)
    assert len(commands) == 2
    assert frames == [bytes((9, 8, 7)) * 540 * 960]
    assert view.phone.dispatch(["status"]) == {"private": True}


@pytest.mark.parametrize("final_status", [0, 1])
def test_snapshot_finishing_after_expiry_sends_no_late_pixels(
    view, tmp_path, monkeypatch, final_status
):
    viewer = view.Viewer.__new__(view.Viewer)
    send = Mock()
    monkeypatch.setattr(viewer, "send_event", send)
    clock = Mock()
    clock.monotonic.return_value = 0.0
    monkeypatch.setattr(view, "time", clock)
    fixture = tmp_path / "synthetic.rgb"
    fixture.write_bytes(struct.pack("<4I", 720, 1280, 1, 1) + bytes(view.RAW_SIZE - 16))
    count = 0
    select_io = view.select.select

    def delayed_read(*args):
        if count == 2:
            clock.monotonic.return_value = 45.0
        return select_io(*args)

    monkeypatch.setattr(view.select, "select", delayed_read)

    @contextmanager
    def capture(cookie, action):
        nonlocal count
        assert action == "screencap" and count < 2
        count += 1
        with fixture.open("rb") as data:
            proc = Mock(stdout=data)
            proc.wait.return_value = 0 if count == 1 else final_status
            yield proc
            clock.monotonic.return_value = 0.2 if count == 1 else 45.0

    monkeypatch.setattr(viewer, "capture", capture)
    if final_status:
        with pytest.raises(view.Denied):
            viewer.snapshots("owner", 1.0)
    else:
        viewer.snapshots("owner", 1.0)
    assert count == 2
    packets = [event.args[1] for event in send.call_args_list]
    assert sum(packet.startswith(b"data:") for packet in packets) == 1
    assert (b": capture-expired\n\n" in packets) == (final_status == 0)


def test_only_authenticated_owner_can_request_fixed_yuu_install(view, monkeypatch):
    owner = grant(view, monkeypatch)
    install = Mock(return_value={"yuu": True})
    monkeypatch.setattr(view.phone, "install_yuu_apk", install)
    with pytest.raises(view.Denied):
        view.session.action("other", TAB, ["yuu-apk"])
    with pytest.raises(view.Denied):
        view.session.action(owner, "other", ["yuu-apk"])
    with pytest.raises(view.phone.Refused):
        view.session.action(owner, TAB, ["yuu-apk", "url"])
    install.assert_not_called()
    assert view.session.action(owner, TAB, ["yuu-apk"]) == {"yuu": True}
    with pytest.raises(view.Denied):
        view.session.action("other", TAB, ["yuu-status"])
    status = Mock(return_value=True)
    monkeypatch.setattr(view.phone, "installed", status)
    assert view.session.action(owner, TAB, ["yuu-status"]) == {"yuu": True}
    status.assert_called_once_with(view.phone.YUU)
    launch = Mock(return_value={"foreground": "com.google.android.apps.nexuslauncher"})
    monkeypatch.setattr(view.phone, "launch", launch)
    assert view.session.action(owner, TAB, ["yuu"]) == {"ok": False}
    launch.return_value = {"foreground": view.phone.YUU}
    assert view.session.action(owner, TAB, ["yuu"]) == {"ok": True}
    install.assert_called_once_with()
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_refresh_reuses_pending_flow_and_old_entries_are_bounded(view, https):
    view.phone.dispatch(["operator"])
    _, first, _ = https()
    cookie = first["Set-Cookie"].split(";", 1)[0]
    for _ in range(10):
        status, response, _ = https(cookie=cookie)
        assert status == 303 and response["Location"] == first["Location"]
    assert len(view.session.flows) == 1
    for _ in range(10):
        assert https()[0] == 303
    assert len(view.session.flows) == 8
    assert cookie.split("=", 1)[1] not in view.session.flows


@pytest.mark.parametrize("redacted_origin", [True, False])
def test_https_identity_boundary_frame_stream_and_revocation(
    view, https, monkeypatch, capsys, redacted_origin
):
    for path in ("/", "/viewer.js", "/auth/callback", "/action", "/video", "/anything"):
        assert https(path)[0] == 403
    view.phone.dispatch(["operator"])
    for headers in (
        {"Host": "other.test"},
        {"CF-Connecting-IP": "192.0.2.1"},
        {"Authorization": "Bearer sample"},
    ):
        assert https(**headers)[0] == 403
    status, headers, _ = https()
    assert status == 303
    link = urllib.parse.urlsplit(headers["Location"])
    assert link.netloc == view.AUTH and link.scheme == "https"
    params = urllib.parse.parse_qs(link.query)
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    nonce = cookie.split("=", 1)[1]
    assert params["code_challenge"] == [
        base64.urlsafe_b64encode(
            hashlib.sha256(view.session.flows[nonce][-1].encode()).digest()
        )
        .decode()
        .rstrip("=")
    ]
    auth = Mock()
    monkeypatch.setattr(view, "authorize", auth)
    form = urllib.parse.urlencode({"state": params["state"][0], "code": "synthetic"})
    assert https("/auth/callback", "POST", form, cookie)[0] == 403
    provider = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "null" if redacted_origin else "https://" + view.AUTH,
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Dest": "document",
    }
    for invalid in (
        {"Origin": "https://other.invalid"},
        {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
        {"Origin": "null", "Sec-Fetch-Mode": "cors"},
        {"Origin": "null", "Sec-Fetch-Dest": "iframe"},
    ):
        assert (
            https("/auth/callback", "POST", form, cookie, **{**provider, **invalid})[0]
            == 403
        )
    auth.assert_not_called()
    status, headers, _ = https(
        "/auth/callback",
        "POST",
        form,
        cookie,
        **provider,
    )
    assert status == 303 and headers["Location"] == "/"
    auth.assert_called_once()
    owner = headers["Set-Cookie"].split(";", 1)[0]
    assert owner != cookie
    assert all(
        flag in headers["Set-Cookie"]
        for flag in ["Secure", "HttpOnly", "SameSite=Strict", "Path=/"]
    )
    assert https(cookie=cookie)[0] == 403
    assert https(cookie=owner)[0] == 200
    assert https("/viewer.js", cookie=owner)[0] == 200
    for headers in (
        {"Origin": "https://other.invalid"},
        {"Origin": "null"},
        {"X-Android-Operator": "0"},
        {"X-Android-Tab": ""},
    ):
        assert https("/action", "POST", b'["connect"]', owner, **headers)[0] == 403
    assert https("/action", "POST", b'["connect"]', owner)[0] == 200
    assert https("/action", "POST", b'["text","blocked"]', owner)[0] == 503
    assert https("/action", "POST", b'["home"]', owner)[0] == 200
    assert https("/video", "POST", b"[]", cookie)[0] == 403
    start = subprocess.Popen
    exit_status = 124

    def synth(cmd, **kwargs):
        assert cmd[-3:] == ["shell", "-T", view.CAPTURE_COMMAND]
        assert cmd[-1] == (
            "trap 'kill -TERM -- -$$' HUP; timeout --foreground -k 5 -s HUP 120 "
            'screenrecord --output-format=frames --size 540x960 - & child=$!; wait "$child"; exit $?'
        )
        assert "-x" not in cmd and "exec-out" not in cmd
        return start(
            [
                "python3",
                "-I",
                "-S",
                "-c",
                (
                    "import sys; "
                    f"sys.stdout.buffer.write({view.HEADER!r} + bytes({view.FRAME}) + "
                    f"{view.HEADER!r} + bytes([1]) * {view.FRAME}); "
                    f"sys.exit({exit_status})"
                ),
            ],
            **kwargs,
        )

    monkeypatch.setattr(view.subprocess, "Popen", synth)
    status, headers, body = https("/video", "POST", b"[]", owner)
    assert status == 200 and "no-store" in headers["Cache-Control"]
    frames = [
        zlib.decompress(base64.b64decode(line[5:]))
        for line in body.splitlines()
        if line.startswith(b"data:")
    ]
    # EOF still flushes the last pending update when Android stops capture.
    assert frames == [bytes(view.FRAME), bytes([1]) * view.FRAME]
    assert b": capture-expired" not in body
    monkeypatch.setattr(view, "CAPTURE_SECONDS", 0)
    status, _, body = https("/video", "POST", b"[]", owner)
    assert status == 200 and body.endswith(b": capture-expired\n\n")
    for exit_status in (0, 17):
        status, _, body = https("/video", "POST", b"[]", owner)
        assert status == 200 and b": capture-expired" not in body
    assert https("/action", "POST", b'["close"]', owner)[0] == 200
    assert https("/video", "POST", b"[]", owner)[0] == 403
    log = capsys.readouterr()
    assert not log.out and not log.err


def physical_mode(view, monkeypatch):
    monkeypatch.setattr(view.phone, "PHYSICAL", True)
    guard = Mock(return_value=("com.yuurewards.app/.Main", b"first"))
    home = Mock(side_effect=lambda window: window == "test.launcher/.Home")
    monkeypatch.setattr(view.phone, "require_operator_screen", guard)
    monkeypatch.setattr(view.phone, "physical_home", home)
    return guard, home


def physical_raw(view, tmp_path):
    row = bytearray()
    for x in range(view.PHYSICAL_WIDTH):
        row.extend((x % 256, 1, 2, 255))
    tail = bytes((9, 11, 22, 255)) * view.PHYSICAL_WIDTH
    source = bytearray(
        struct.pack("<4I", view.PHYSICAL_WIDTH, view.PHYSICAL_HEIGHT, 1, 1)
    )
    source.extend(row)
    source.extend(tail * (view.PHYSICAL_HEIGHT - 1))
    path = tmp_path / "physical.rgb"
    path.write_bytes(source)
    return source, path


def test_physical_geometry_requires_portrait_rgba_and_downsamples(view, tmp_path):
    source, _ = physical_raw(view, tmp_path)
    frame = view.display_physical_rgb(source)
    assert (
        len(frame)
        == view.PHYSICAL_FRAME
        == view.PHYSICAL_STREAM_WIDTH * view.PHYSICAL_STREAM_HEIGHT * 3
    )
    assert frame[:3] == bytes((0, 1, 2))
    assert frame[3:6] == bytes((3, 1, 2))  # Every third source pixel, skipping x=1/2.
    assert frame[400 * 3 - 3 : 400 * 3] == bytes((173, 1, 2))
    assert frame[400 * 3 : 400 * 3 + 3] == bytes((9, 11, 22))  # Source row 3.
    assert frame[-3:] == bytes((9, 11, 22))
    rotated = bytearray(source)
    rotated[:16] = struct.pack("<4I", view.PHYSICAL_HEIGHT, view.PHYSICAL_WIDTH, 1, 1)
    wrong_format = bytearray(source)
    wrong_format[8:12] = struct.pack("<I", 2)
    for bad in (source[:-1], source + b"x", rotated, wrong_format):
        with pytest.raises(view.Denied):
            view.display_physical_rgb(bad)


def test_physical_video_uses_only_guarded_bounded_screencap(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    guard.reset_mock()
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.respond = Mock()
    viewer.snapshots = Mock()
    viewer.send_event = Mock(return_value=True)
    viewer.capture = Mock(side_effect=AssertionError("screenrecord must not start"))
    viewer.video(owner)
    guard.assert_called_once_with()
    viewer.capture.assert_not_called()
    viewer.respond.assert_called_once_with(200, kind="text/event-stream")
    viewer.send_event.assert_called_once_with(owner, b": connected\n\n")
    assert viewer.snapshots.call_args.args[0] == owner
    assert viewer.snapshots.call_args.args[1] > time.monotonic()

    guard.side_effect = view.phone.Refused("locked")
    blocked = view.Viewer.__new__(view.Viewer)
    blocked.respond = Mock()
    blocked.snapshots = Mock()
    blocked.send_event = Mock()
    blocked.capture = Mock()
    with pytest.raises(view.phone.Refused):
        blocked.video(owner)
    blocked.respond.assert_not_called()
    blocked.snapshots.assert_not_called()
    blocked.capture.assert_not_called()

    guard.side_effect = None
    with pytest.raises(view.Denied):
        blocked.video("invalid")
    assert view.phone.dispatch(["status"]) == {"private": True}


def test_physical_capture_uses_adb_prefix_and_operator_guard(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    guard.reset_mock()
    prefix = ["/synthetic/adb", "-d"]
    adb_prefix = Mock(return_value=prefix)
    monkeypatch.setattr(view.phone, "adb_prefix", adb_prefix)
    proc = Mock(stdout=None)
    popen = Mock(return_value=proc)
    monkeypatch.setattr(view.subprocess, "Popen", popen)
    viewer = view.Viewer.__new__(view.Viewer)
    with viewer.capture(owner, "screencap") as running:
        assert running is proc
    assert popen.call_args.args[0] == [*prefix, "shell", "-T", "screencap"]
    guard.assert_called_once_with()
    proc.terminate.assert_called_once_with()
    assert proc.stdout is None


def test_physical_snapshots_stream_scaled_frames_and_recheck_frames(
    view, tmp_path, monkeypatch
):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    guard.reset_mock()
    _, path = physical_raw(view, tmp_path)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.connection.gettimeout.return_value = 8
    viewer.wfile = Mock()
    now = 0.0
    clock = Mock()
    clock.monotonic.side_effect = lambda: now

    def sleep(seconds):
        nonlocal now
        now = 5.0

    clock.sleep.side_effect = sleep
    monkeypatch.setattr(view, "time", clock)
    calls = []

    @contextmanager
    def capture(cookie, action):
        assert cookie == owner and action == "screencap"
        calls.append(action)
        with path.open("rb") as stream:
            proc = Mock(stdout=stream)
            proc.wait.return_value = 0
            yield proc

    monkeypatch.setattr(viewer, "capture", capture)
    viewer.capture_focus = guard.return_value
    viewer.snapshots(owner, 5.0)
    assert calls == ["screencap"]
    events = [call.args[0] for call in viewer.wfile.write.call_args_list]
    frames = [
        zlib.decompress(base64.b64decode(e[5:].split(b",", 1)[1]))
        for e in events
        if e.startswith(b"data:")
    ]
    assert len(frames) == 1 and len(frames[0]) == view.PHYSICAL_FRAME
    assert frames[0][:6] == bytes((0, 1, 2, 3, 1, 2))
    assert events[-1] == b": capture-expired\n\n"
    assert guard.call_count >= 1

    guard.side_effect = view.phone.Refused("locked")
    blocked = Mock()
    blocked.connection.gettimeout.return_value = 8
    blocked.wfile = Mock()
    with pytest.raises(view.phone.Refused):
        view.Viewer.send_event(blocked, owner, b"data:frame")
    blocked.wfile.write.assert_not_called()
    guard.side_effect = None
    guard.return_value = False
    with pytest.raises(view.phone.Refused):
        view.Viewer.send_event(blocked, owner, b"data:frame")
    blocked.wfile.write.assert_not_called()
    assert viewer.connection.settimeout.call_args_list[-2:] == [
        call(view.WRITE_TIMEOUT),
        call(8),
    ]


def test_physical_actions_route_guard_home_and_no_device_settings(view, monkeypatch):
    guard, physical_home = physical_mode(view, monkeypatch)
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    phone = view.phone
    phone.adb.reset_mock()
    gesture = Mock(return_value={"ok": True})
    monkeypatch.setattr(phone, "gesture", gesture)
    assert view.session.action(owner, TAB, ["connect"]) == {"yuu": False}
    assert phone.adb.call_args_list == [
        call("shell", "pm", "list", "packages", phone.YUU)
    ]
    gesture.assert_not_called()
    install = Mock(return_value={"yuu": True})
    monkeypatch.setattr(phone, "install_yuu_apk", install)
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["yuu-apk"])
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["yuu-status"])
    install.assert_not_called()

    guard.return_value = ("test.launcher/.Home", b"home")
    for action in (
        ["wake"],
        ["enter"],
        ["delete"],
        ["tap", 10, 11],
        ["swipe", 10, 500, 20, 200, 300],
    ):
        with pytest.raises(view.Denied):
            view.session.action(owner, TAB, action)
    gesture.assert_not_called()
    guard.return_value = (phone.STORE + "/.Listing", b"play")
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["tap", 10, 11])
    gesture.assert_not_called()
    guard.return_value = ("com.yuurewards.app/.Main", b"first")
    assert view.session.action(owner, TAB, ["home"]) == {"ok": True}
    gesture.assert_called_once_with("home", [])
    physical_home.assert_not_called()

    gesture.reset_mock()
    command = prepare_handoff(view, owner)
    guard.side_effect = [
        ("com.yuurewards.app/.Main", b"first"),
        ("com.android.launcher3/.Launcher", b"other"),
        ("test.launcher/.Home", b"home"),
    ]
    monkeypatch.setattr(view.time, "sleep", Mock())
    assert view.session.action(owner, TAB, command) == {"private": False}
    assert physical_home.call_args_list == [
        call("com.android.launcher3/.Launcher"),
        call("test.launcher/.Home"),
    ]
    gesture.assert_called_once_with("home", [])
    assert not (phone.STATE / "private").exists()
    assert not (phone.WEB / "active").exists()


def test_physical_page_static_config_and_no_sideload_ui(view, https, monkeypatch):
    physical_mode(view, monkeypatch)
    nonce, data = begin(view)
    monkeypatch.setattr(view, "authorize", Mock())
    owner = view.session.authenticate(nonce, data)
    cookie = f"{view.COOKIE}={owner}"
    status, headers, body = https("/", cookie=cookie)
    assert status == 200
    html = body.decode()
    assert 'width="400" height="890"' in html
    assert 'data-touch-width="1200" data-touch-height="2670"' in html
    assert '<body class="physical" data-backend="seeker">' in html
    assert "aspect-ratio: 400 / 890" in html
    assert "SEEKER" in html and "Android 16" not in html
    assert 'data-action="wake"' not in html and "篩選後" in html
    assert 'id="install"' not in html and "yuu-apk" not in html
    assert "Aptoide" not in html and "APK" not in html
    assert '<script src="/viewer.js" defer></script>' in html
    assert html.count("<script") == 1 and "javascript:" not in html
    csp = headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-eval" not in csp
    assert https("/?width=999", cookie=cookie)[0] == 403
    assert https("/viewer.js", cookie=cookie)[0] == 200
    monkeypatch.setattr(view.phone, "PHYSICAL", False)
    emulator = view.render_page().decode()
    assert 'width="540" height="960"' in emulator
    assert 'data-touch-width="720" data-touch-height="1280"' in emulator
    assert 'data-backend="emulator"' in emulator
    assert "ANDROID 16" in emulator and 'id="install"' in emulator
    assert "{{" not in emulator and "{{" not in html


def test_slow_physical_check_cannot_release_expired_frame(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.wfile = Mock()
    start = time.monotonic()
    now = start

    def slow_check():
        nonlocal now
        now = start + 10
        return ("com.yuurewards.app/.Main", b"first")

    monkeypatch.setattr(view.time, "monotonic", lambda: now)
    guard.side_effect = slow_check
    assert viewer.send_event(owner, b"data:frame", until=start + 2) is False
    viewer.wfile.write.assert_not_called()
    now = start
    view.session.idle = start + 1
    with pytest.raises(view.Denied):
        viewer.send_event(owner, b"data:frame", until=start + 60)
    viewer.wfile.write.assert_not_called()


def test_replaced_window_frame_is_discarded_even_for_same_component(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.wfile = Mock()
    viewer.capture_focus = guard.return_value
    guard.return_value = (viewer.capture_focus[0], b"replacement")
    assert viewer.send_event(owner, b"data:stale")
    viewer.wfile.write.assert_called_once_with(b": view changed\n\n")


def test_physical_gesture_requires_the_painted_window(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    viewer = view.Viewer.__new__(view.Viewer)
    viewer.connection = Mock()
    viewer.wfile = Mock()
    viewer.capture_focus = guard.return_value
    gesture = Mock(return_value={"ok": True})
    monkeypatch.setattr(view.phone, "gesture", gesture)
    assert viewer.send_event(owner, b"data:synthetic")
    frame = viewer.wfile.write.call_args.args[0]
    ref = frame[5:].split(b",", 1)[0].decode("ascii")
    assert len(ref) == 16
    for cmd in (["tap", 20, 30], ["tap", 20, 30, "old"], ["back", "old"]):
        with pytest.raises(view.Denied):
            view.session.action(owner, TAB, cmd)
    gesture.assert_not_called()
    view.session.action(owner, TAB, ["tap", 20, 30, ref])
    gesture.assert_called_once_with(
        "tap",
        [20, 30],
        expected=viewer.capture_focus,
        until=min(view.session.expires, view.session.idle),
    )
    guard.return_value = (viewer.capture_focus[0], b"new")
    assert viewer.send_event(owner, b"data:synthetic")
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["tap", 20, 30, ref])
    assert gesture.call_count == 1


def test_slow_physical_home_guard_cannot_outlive_confirmation(view, monkeypatch):
    guard, _ = physical_mode(view, monkeypatch)
    owner = grant(view, monkeypatch)
    command = prepare_handoff(view, owner)
    start = time.monotonic()
    now = start
    gesture = Mock()
    monkeypatch.setattr(view.phone, "gesture", gesture)

    def slow_check():
        nonlocal now
        now = start + 65
        return ("com.yuurewards.app/.Main", b"window")

    monkeypatch.setattr(view.time, "monotonic", lambda: now)
    guard.side_effect = slow_check
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, command)
    gesture.assert_not_called()
    assert (view.phone.STATE / "private").exists()
