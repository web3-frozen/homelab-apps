"""Operator tests use temporary certificates, synthetic frames and a fake IdP."""

import base64
import hashlib
import http.client
import os
import ssl
import subprocess
import threading
import time
import urllib.parse
import zlib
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
    with pytest.raises(view.Denied):
        view.session.action(owner, TAB, ["resume"])
    assert phone.dispatch(["status"]) == {"private": True}
    phone.foreground.side_effect = [
        phone.Refused("No focused window"),
        "com.google.android.apps.nexuslauncher/.Main",
    ]
    assert view.session.action(owner, TAB, ["resume"]) == {"private": False}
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

    def synth(cmd, **kwargs):
        assert (
            "screenrecord" in cmd and "--output-format=frames" in cmd and cmd[-1] == "-"
        )
        return start(
            [
                "python3",
                "-I",
                "-S",
                "-c",
                f"import sys; sys.stdout.buffer.write({view.HEADER!r} + bytes({view.FRAME}))",
            ],
            **kwargs,
        )

    monkeypatch.setattr(view.subprocess, "Popen", synth)
    status, headers, body = https("/video", "POST", b"[]", owner)
    assert status == 200 and "no-store" in headers["Cache-Control"]
    assert zlib.decompress(base64.b64decode(body.split(b"data:")[1])) == bytes(
        view.FRAME
    )
    assert https("/action", "POST", b'["close"]', owner)[0] == 200
    assert https("/video", "POST", b"[]", owner)[0] == 403
    log = capsys.readouterr()
    assert not log.out and not log.err
