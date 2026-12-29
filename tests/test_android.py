"""Deployment and device boundaries for the PVE2 Android phone."""

import fcntl
import json
import os
import shutil
import socket
import socketserver
import ssl
import subprocess
import threading
from pathlib import Path
from unittest.mock import ANY, Mock, call

import pytest
import yaml

WORKLOADS = Path(__file__).resolve().parents[1] / "workloads"
ROOT = WORKLOADS / "android"
KVM = "devices.homelab.local/kvm"


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import control

    monkeypatch.setattr(control, "STATE", tmp_path)
    monkeypatch.setattr(control, "WEB", tmp_path / "web")
    control.WEB.mkdir()
    monkeypatch.setattr(control, "SETUP", tmp_path / "s")
    return control


def test_rendered_phone_only_on_pve2():
    if not shutil.which("kubectl"):
        pytest.skip("Install kubectl to render Kustomize")
    raw = subprocess.check_output(["kubectl", "kustomize", str(ROOT)], text=True)
    objects = list(yaml.safe_load_all(raw))
    kinds = {obj["kind"]: obj for obj in objects}
    assert not ({"Ingress", "RoleBinding", "Secret"} & kinds.keys())
    for obj in objects:
        if obj["kind"] in {
            "Namespace",
            "ValidatingAdmissionPolicy",
            "ValidatingAdmissionPolicyBinding",
        }:
            assert "namespace" not in obj["metadata"]
        else:
            assert obj["metadata"]["namespace"] == "android"
    deployment = kinds["Deployment"]["spec"]
    assert deployment["replicas"] == 1 and deployment["strategy"]["type"] == "Recreate"
    pvc = kinds["PersistentVolumeClaim"]
    assert pvc["spec"]["accessModes"] == ["ReadWriteOnce"]
    assert pvc["spec"]["storageClassName"] == "longhorn"
    assert (
        "Delete=false"
        in pvc["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]
    )
    phone = deployment["template"]["spec"]
    plugin = kinds["DaemonSet"]["spec"]["template"]["spec"]
    for pod in (phone, plugin):
        assert not pod["automountServiceAccountToken"]
        assert not pod.get("hostNetwork") and not pod.get("hostPID")
        terms = pod["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"]
        assert len(terms) == 1
        expressions = terms[0]["matchExpressions"]
        assert {
            "key": "kubernetes.io/hostname",
            "operator": "In",
            "values": ["k3s-worker-5", "k3s-worker-6"],
        } in expressions
        for role in ("control-plane", "etcd"):
            assert {
                "key": f"node-role.kubernetes.io/{role}",
                "operator": "DoesNotExist",
            } in expressions
        for container in pod.get("initContainers", []) + pod["containers"]:
            assert "@sha256:" in container["image"]
            security = container["securityContext"]
            assert security["readOnlyRootFilesystem"]
            assert (
                not security.get("privileged")
                and not security["allowPrivilegeEscalation"]
            )
            assert security["capabilities"]["drop"] == ["ALL"]
    assert all("hostPath" not in vol for vol in phone["volumes"])
    assert {v["hostPath"]["path"] for v in plugin["volumes"]} == {
        "/var/lib/kubelet/device-plugins",
        "/dev/kvm",
    }
    device = json.loads(plugin["containers"][0]["args"][-1])
    assert device["groups"] == [
        {"count": 1, "paths": [{"path": "/dev/kvm", "permissions": "rw"}]}
    ]
    assert (
        KVM
        in kinds["ValidatingAdmissionPolicy"]["spec"]["validations"][0]["expression"]
    )
    assert kinds["ValidatingAdmissionPolicyBinding"]["spec"]["validationActions"] == [
        "Deny"
    ]
    emulator, bridge, viewer = phone["containers"]
    probe = emulator["startupProbe"]
    assert deployment["progressDeadlineSeconds"] > (
        probe["periodSeconds"] * probe["failureThreshold"]
    )
    assert "emulator_playstore_14.0_" in emulator["image"]
    assert emulator["resources"]["limits"][KVM] == 1
    assert "tls" not in {v["name"] for v in emulator["volumeMounts"]}
    for container in (bridge, viewer):
        assert KVM not in container["resources"]["limits"]
        assert all(v.get("subPath") != "home" for v in container["volumeMounts"])
    assert "tls" not in {v["name"] for v in viewer["volumeMounts"]}
    assert "viewer-tls" not in {v["name"] for v in bridge["volumeMounts"]}
    setup_mount = next(v for v in bridge["volumeMounts"] if v["name"] == "setup")
    assert setup_mount["readOnly"]
    assert (
        next(v for v in phone["volumes"] if v["name"] == "setup")["emptyDir"]["medium"]
        == "Memory"
    )
    configs = {o["metadata"]["name"] for o in objects if o["kind"] == "ConfigMap"}
    assert configs == {
        v["configMap"]["name"] for v in phone["volumes"] if "configMap" in v
    }
    services = {
        o["metadata"]["name"]: o["spec"] for o in objects if o["kind"] == "Service"
    }
    assert set(services) == {"android-control", "android-viewer"}
    service = services["android-control"]
    assert (
        service["clusterIP"] == "None"
        and service.get("type", "ClusterIP") == "ClusterIP"
    )
    assert [port["port"] for port in service["ports"]] == [8443]
    assert services["android-viewer"]["ports"] == [
        {"name": "https", "port": 8444, "targetPort": "operator", "protocol": "TCP"}
    ]
    assert services["android-viewer"].get("type", "ClusterIP") == "ClusterIP"
    [route] = [o["spec"] for o in objects if o["kind"] == "IngressRoute"]
    assert route["entryPoints"] == ["web"]
    [rule] = route["routes"]
    assert rule["match"] == (
        "Host(`android.dummysui.monster`) && Header(`X-Forwarded-Proto`, `https`) "
        "&& Header(`CF-Connecting-IP`, `221.124.77.37`)"
    )
    assert rule["middlewares"] == [{"name": "android-home"}, {"name": "android-limit"}]
    assert rule["services"] == [
        {
            "name": "android-viewer",
            "port": 8444,
            "scheme": "https",
            "serversTransport": "android-viewer",
        }
    ]
    assert kinds["ServersTransport"]["spec"] == {
        "serverName": "android.dummysui.monster"
    }
    home = next(
        o
        for o in objects
        if o["metadata"]["name"] == "android-home" and o["kind"] == "Middleware"
    )
    assert home["spec"] == {
        "ipAllowList": {"sourceRange": ["221.124.77.37/32"], "ipStrategy": {"depth": 1}}
    }


def test_only_control_path_is_open():
    deny, android = yaml.safe_load_all((ROOT / "network-policy.yaml").read_text())
    t3, update = yaml.safe_load_all(
        (WORKLOADS / "t3code/network-policy.yaml").read_text()
    )
    assert deny["spec"] == {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}
    for rule, direction, name in (
        (android["spec"]["ingress"][0], "from", "t3code"),
        (t3["spec"]["egress"][0], "to", "android"),
    ):
        assert rule[direction] == [
            {
                "namespaceSelector": {
                    "matchLabels": {"kubernetes.io/metadata.name": name}
                },
                "podSelector": {"matchLabels": {"app": name}},
            }
        ]
        assert rule["ports"] == [{"protocol": "TCP", "port": 8443}]
    assert android["spec"]["ingress"][1:] == [
        {
            "from": [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                    },
                    "podSelector": {
                        "matchLabels": {"app.kubernetes.io/name": "traefik"}
                    },
                }
            ],
            "ports": [{"protocol": "TCP", "port": 8444}],
        }
    ]
    assert "android" not in json.dumps(update)
    dns, internet = android["spec"]["egress"]
    assert {p["port"] for p in dns["ports"]} == {53}
    assert set(internet["to"][0]["ipBlock"]["except"]) >= {
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "100.64.0.0/10",
    }


def test_reboot_preserves_data_and_identity(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import boot

    monkeypatch.setattr(boot, "SDK", tmp_path)
    run = Mock()
    monkeypatch.setattr(boot.subprocess, "run", run)
    image = tmp_path / boot.IMAGE / "system.img"
    with pytest.raises(SystemExit, match="Google Play"):
        boot.prepare(tmp_path)
    image.parent.mkdir(parents=True)
    image.touch()
    boot.prepare(tmp_path)
    home = tmp_path / ".android"
    assert run.call_args_list[0].args[0][1] == "keygen"
    (home / "initial-setup").unlink()
    data = home / "avd/phone.avd/userdata-qemu.img"
    data.write_bytes(b"state")
    (home / "adbkey").touch()
    run.reset_mock()
    boot.prepare(tmp_path)
    assert data.read_bytes() == b"state"
    assert not (home / "initial-setup").exists()
    run.assert_called_once_with([boot.ADB, "start-server"], check=True, timeout=15)
    assert not {"-wipe-data", "-writable-system", "-no-auth"} & set(boot.ARGS)
    assert boot.ARGS[boot.ARGS.index("-accel") + 1] == "on"


def test_shutdown_prefers_guest_power_off(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import boot

    run = Mock(side_effect=[None, subprocess.CalledProcessError(1, ["adb"])])
    console = Mock()
    monkeypatch.setattr(boot.subprocess, "run", run)
    monkeypatch.setattr(boot, "console", console)
    boot.power_off()
    assert run.call_args.args[0][-4:] == ["shell", "svc", "power", "shutdown"]
    console.assert_not_called()
    boot.power_off()
    console.assert_called_once_with("kill")


@pytest.mark.parametrize("pause_via", ["desktop", "t3"])
def test_initial_setup_is_bounded_and_stops_after_adb(
    control, tmp_path, monkeypatch, pause_via
):
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import boot

    pending = tmp_path / "initial-setup"
    pending.touch()
    monkeypatch.setattr(boot, "PENDING", pending)
    monkeypatch.setattr(boot, "SETUP", control.SETUP)
    console = Mock(return_value=b"I am alive!\nOK\n")
    monkeypatch.setattr(boot, "console", console)
    offline = subprocess.CompletedProcess([], 1, stdout=b"")
    online = subprocess.CompletedProcess([], 0, stdout=b"1\n")
    monkeypatch.setattr(
        boot.subprocess,
        "run",
        Mock(side_effect=[offline, online, online, online, offline]),
    )
    monkeypatch.setattr(
        boot.subprocess,
        "check_output",
        Mock(side_effect=[b"", b"package:store.apk\n", b"package:store.apk\n"]),
    )
    with socketserver.UnixStreamServer(str(control.SETUP), boot.SetupHandler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            boot.probe(False)
            assert control.dispatch(["status"])["setup_required"]
            with pytest.raises(control.Refused, match="Finish initial setup"):
                control.dispatch(["operator"])
            for command in (
                ["store"],
                ["install"],
                ["text", "test"],
                ["shell"],
                ["tap", 721, 80],
                ["swipe", 4, 5, 6, 7, -1],
            ):
                with pytest.raises(control.Refused):
                    control.dispatch(command)
            console.assert_called_once_with("ping")
            assert control.dispatch(["tap", 1, 2]) == {"ok": True}
            assert console.call_args_list[-2:] == [
                call("event", "mouse", "1", "2", "0", "1", deadline=ANY),
                call("event", "mouse", "1", "2", "0", "0", deadline=ANY),
            ]
            assert control.dispatch(["swipe", 11, 12, 31, 32, 0])["ok"]
            console.assert_called_with(
                "event", "mouse", "31", "32", "0", "0", deadline=ANY
            )
            with pytest.raises(SystemExit, match="Finish initial setup"):
                control.private_mode("begin-login")
            assert control.dispatch(["status"]) == {"private": True}
            with pytest.raises(control.Refused, match="Private mode"):
                control.dispatch(["screen"])
            control.private_mode("resume")
            with pytest.raises(SystemExit):
                boot.probe(False)
            assert pending.exists()
            # Simulate the worker finishing a gesture after its client went away.
            with control.SETUP.with_suffix(".lock").open("a") as gesture:
                fcntl.flock(gesture, fcntl.LOCK_EX)
                boot.probe(False)
                assert pending.exists()
                finished = threading.Event()

                def pause():
                    if pause_via == "t3":
                        with control.locked():
                            assert control.dispatch(["pause"]) == {"private": True}
                    else:
                        control.private_mode("pause")
                    finished.set()

                thread_pause = threading.Thread(target=pause)
                thread_pause.start()
                assert not finished.wait(0.1)
            thread_pause.join(timeout=3)
            assert finished.is_set()
            assert control.dispatch(["status"]) == {"private": True}
            for command in (["screen"], ["tap", 1, 2]):
                with pytest.raises(control.Refused, match="Private mode"):
                    control.dispatch(command)
            control.private_mode("resume")
            boot.probe(False)
            assert not pending.exists()
            with pytest.raises(control.Refused):
                control.dispatch(["tap", 1, 2])
            with pytest.raises(SystemExit):
                boot.probe(False)
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_private_mode_survives_new_requests(control, monkeypatch):
    adb = Mock()
    monkeypatch.setattr(control, "adb", adb)
    control.private_mode("pause")
    assert control.dispatch(["status"]) == {"private": True}
    for cmd in (["store"], ["yuu"], ["ui"], ["screen"], ["tap", 1, 2], ["resume"]):
        with pytest.raises(control.Refused, match="Private mode"):
            control.dispatch(cmd)
    adb.assert_not_called()
    control.private_mode("resume")
    adb.side_effect = [
        b"1\n",
        b"package:com.android.vending\n",
        b"package:com.yuurewards.app.other\n",
    ]
    status = control.dispatch(["status"])
    assert status["booted"] and status["play_store"] and not status["yuu"]


def test_operator_login_excludes_other_sessions_and_resume(control):
    control.private_mode("begin-login")
    for action in ("resume", "begin-login", "resume"):
        with pytest.raises(SystemExit, match="active"):
            control.private_mode(action)
        assert control.dispatch(["status"]) == {"private": True}
    control.private_mode("end-login")
    assert control.dispatch(["status"]) == {"private": True}
    control.private_mode("resume")
    assert not (control.STATE / "private").exists()


def test_commands_are_bounded_and_store_is_explicit(control, monkeypatch):
    monkeypatch.setattr(control, "foreground", lambda: "com.example/.Main")
    adb = Mock(return_value=b"Status: ok\n")
    monkeypatch.setattr(control, "adb", adb)
    control.dispatch(["store"])
    args = adb.call_args.args
    assert args[-4:] == (
        "-d",
        "market://details?id=com.yuurewards.app",
        "-p",
        "com.android.vending",
    )
    adb.reset_mock()
    bad_requests: list[object] = [
        [],
        {},
        ["shell", "whoami"],
        ["store", "other.id"],
        ["tap", True, 2],
        ["tap", 720, 20],
        ["swipe", 0, 0, -1, 6, 2],
        ["swipe", 0, 0, 1, 1, 3001],
        ["text", "$(id)"],
        ["text", "a; exit"],
        ["text", "x\n"],
        ["text", "x" * 121],
    ]
    for invalid in bad_requests:
        with pytest.raises(control.Refused):
            control.dispatch(invalid)
    adb.assert_not_called()
    control.dispatch(["tap", 0, 1279])
    control.dispatch(["text", "yuu HK"])
    assert adb.call_args_list == [
        call("shell", "input", "tap", "0", "1279"),
        call("shell", "input", "text", "yuu%sHK"),
    ]


def test_credential_screens_are_blocked(control, monkeypatch):
    monkeypatch.setattr(control, "foreground", lambda: "com.google.android.gms/.Login")
    adb = Mock()
    monkeypatch.setattr(control, "adb", adb)
    for cmd in (["ui"], ["screen"], ["text", "ordinary"]):
        with pytest.raises(control.Refused, match="Sign-in"):
            control.dispatch(cmd)
    adb.assert_not_called()
    adb.return_value = b'<hierarchy><node password="true"/></hierarchy>'
    with pytest.raises(control.Refused, match="Password"):
        control.ui()
    monkeypatch.setattr(control, "foreground", lambda: "com.example/.Main")
    with pytest.raises(control.Refused, match="Password"):
        control.dispatch(["screen"])


def test_play_uses_private_install_instead_of_a_coordinate_click(control, monkeypatch):
    # The focus field is in displays, not windows, on this API 34 Play AVD.
    focus = b"  mCurrentFocus=Window{fbbb u0 com.android.vending/.Main}\n"
    adb = Mock(return_value=focus)
    monkeypatch.setattr(control, "adb", adb)
    for action in (
        ["tap", 100, 400],
        ["swipe", 2, 3, 2, 3, 0],
        ["enter"],
        ["text", "confirm"],
    ):
        with pytest.raises(control.Refused, match="private operator"):
            control.dispatch(action)
    adb.assert_called_with("shell", "dumpsys", "window", "displays")
    adb.side_effect = [b"", b"Status: ok", focus]
    assert control.dispatch(["install"])["private"]
    assert adb.call_args_list[-2].args[-3:] == (
        "market://details?id=com.yuurewards.app",
        "-p",
        "com.android.vending",
    )
    assert all(c.args[1] != "input" for c in adb.call_args_list)
    assert control.dispatch(["status"]) == {"private": True}
    control.private_mode("resume")
    adb.side_effect = [b"package:com.yuurewards.app\n"]
    assert control.dispatch(["install"]) == {"private": False, "yuu": True}
    adb.side_effect = [b"", b"Error: launch failed"]
    with pytest.raises(control.Refused, match="launch"):
        control.dispatch(["install"])
    assert control.dispatch(["status"]) == {"private": True}


def test_install_handoff_checks_privacy_without_repeating_the_launch(monkeypatch):
    pytest.importorskip(
        "mcp", reason="Install scripts/android-requirements.txt for MCP"
    )
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    failure = client.ToolError("Cannot verify the foreground window.")
    send = Mock(side_effect=[failure, {"private": True}])
    monkeypatch.setattr(client, "command", send)
    result = client.prepare_yuu_install()
    assert result["private"] is True and result["listing_verified"] is False
    assert result["warning"] == str(failure)
    assert send.call_args_list == [call("install"), call("status")]

    send.side_effect = [failure, {"private": False}]
    with pytest.raises(client.ToolError, match="foreground"):
        client.prepare_yuu_install()
    send.side_effect = [failure, client.ToolError("Device unavailable")]
    with pytest.raises(client.ToolError, match="Could not verify private mode"):
        client.prepare_yuu_install()

    send.reset_mock()
    send.side_effect = [{"yuu": True, "private": False}]
    assert client.prepare_yuu_install() == {"yuu": True, "private": False}
    send.assert_called_once_with("install")


def test_mtls_requires_the_pinned_client(control, tmp_path, monkeypatch):
    def issue(name):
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
                f"/CN={name}",
                "-addext",
                f"subjectAltName=DNS:{name}",
                "-addext",
                "basicConstraints=critical,CA:FALSE",
                "-keyout",
                f"{name}.key",
                "-out",
                f"{name}.crt",
            ],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    for name in ("tls", "client", "other"):
        issue(name)
    monkeypatch.setattr(control, "TLS", tmp_path)
    monkeypatch.setattr(control, "CLIENT", tmp_path / "client.crt")
    dispatch = Mock(return_value={"ok": True})
    monkeypatch.setattr(control, "dispatch", dispatch)
    with socketserver.TCPServer(("127.0.0.1", 0), control.Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:

            def send(name, data):
                ctx = ssl.create_default_context(cafile=str(tmp_path / "tls.crt"))
                if name:
                    ctx.load_cert_chain(
                        tmp_path / f"{name}.crt", tmp_path / f"{name}.key"
                    )
                with (
                    socket.create_connection(
                        ("127.0.0.1", server.server_address[1]), timeout=3
                    ) as raw,
                    ctx.wrap_socket(raw, server_hostname="tls") as conn,
                ):
                    conn.sendall(data)
                    return json.loads(conn.recv(4096))

            for identity in (None, "other"):
                with pytest.raises((ssl.SSLError, ConnectionError)):
                    send(identity, b'["status"]\n')
            assert "error" in send("client", b" " * 1024 + b"\n")
            dispatch.assert_not_called()
            assert send("client", b'["status"]\n') == {"result": {"ok": True}}
            dispatch.assert_called_once_with(["status"])
        finally:
            server.shutdown()
            thread.join(timeout=3)


@pytest.mark.parametrize("exit_code", [0, 3])
def test_operator_login_leaves_bridge_paused(tmp_path, exit_code):
    log = tmp_path / "events"
    for tool in ("kubectl", "scrcpy", "adb"):
        binary = tmp_path / tool
        binary.write_text(
            """#!/bin/bash
echo "${0##*/} $* ${ADB_SERVER_SOCKET:-}" >> "$EVENTS"
if [[ "$*" == *port-forward* ]]; then
  echo 'Forwarding from 127.0.0.1:15037 -> 5037'
  echo 'Forwarding from 127.0.0.1:27183 -> 27183'
  exec sleep 15
fi
if [[ "${0##*/}" == scrcpy ]]; then exit "$SCRCPY_EXIT"; fi
"""
        )
        binary.chmod(0o700)
    result = subprocess.run(
        ["bash", str(WORKLOADS.parent / "scripts/android-session.sh"), "login"],
        env={
            "PATH": str(tmp_path) + os.pathsep + os.defpath,
            "HOSTNAME": "desktop",
            "EVENTS": str(log),
            "SCRCPY_EXIT": str(exit_code),
        },
        check=False,
        capture_output=True,
        timeout=5,
    )
    assert result.returncode == exit_code
    rollout, pause, forward, play, mirror, finish = log.read_text().splitlines()
    assert "rollout status" in rollout
    assert "control.py begin-login" in pause
    assert "control.py end-login" in finish
    assert "resume" not in log.read_text()
    assert (
        "port-forward --address 127.0.0.1 deployment/android 15037:5037 27183:27183"
        in forward
    )
    assert "market://details?id=com.yuurewards.app -p com.android.vending" in play
    assert "--force-adb-forward" in mirror and "tcp:127.0.0.1:15037" in mirror
