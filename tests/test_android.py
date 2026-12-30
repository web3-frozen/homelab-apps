"""Deployment and device boundaries for the PVE2 Android phone."""

import asyncio
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import shutil
import socket
import socketserver
import ssl
import subprocess
import threading
import zipfile
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, Mock, call

import pytest
import yaml

WORKLOADS = Path(__file__).resolve().parents[1] / "workloads"
ROOT = WORKLOADS / "android"
KVM = "devices.homelab.local/kvm"


@pytest.fixture
def control(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import control

    monkeypatch.setattr(control, "STATE", tmp_path / "state")
    control.STATE.mkdir()
    monkeypatch.setattr(control, "WEB", tmp_path / "web")
    control.WEB.mkdir()
    monkeypatch.setattr(control, "SETUP", tmp_path / "s")
    monkeypatch.setattr(control, "download", None)
    monkeypatch.setattr(control.yuu_apk, "STAGING", tmp_path)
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
    # Keep bursty runner jobs off the active phone's worker, in either
    # scheduling order. The standby registrar must not reserve a second node.
    assert "podAntiAffinity" not in plugin["affinity"]
    assert phone["affinity"]["podAntiAffinity"] == {
        "requiredDuringSchedulingIgnoredDuringExecution": [
            {
                "namespaces": ["actions-runner-system"],
                "topologyKey": "kubernetes.io/hostname",
                "labelSelector": {
                    "matchLabels": {"ci.homelab/isolated-runner": "true"}
                },
            }
        ]
    }
    for pod in (phone, plugin):
        assert not pod["automountServiceAccountToken"]
        assert not pod.get("hostNetwork") and not pod.get("hostPID")
        assert not pod.get("shareProcessNamespace")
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
    # The pinned base provides the emulator binary. The read-only SDK mount
    # determines the Android release independently from the base image tag.
    assert "emulator_playstore_14.0_" in emulator["image"]
    volumes = {v["name"]: v for v in phone["volumes"]}
    assert volumes["data"]["persistentVolumeClaim"]["claimName"] == "android-home-api36"
    assert {
        obj["metadata"]["name"]
        for obj in objects
        if obj["kind"] == "PersistentVolumeClaim"
    } == {"android-home", "android-home-api36"}
    assert all(
        "Delete=false"
        in obj["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]
        for obj in objects
        if obj["kind"] == "PersistentVolumeClaim"
    )
    (system_mount,) = [
        v
        for v in emulator["volumeMounts"]
        if v["mountPath"].startswith("/opt/android/")
    ]
    assert system_mount["readOnly"]
    assert (
        system_mount["mountPath"]
        == "/opt/android/system-images/android-36.1/google_apis_playstore/x86_64"
    )
    assert system_mount["subPath"].startswith("sdk/")
    assert {m.get("subPath") for m in phone["initContainers"][1]["volumeMounts"]} == {
        None,
        "sdk",
    }
    assert emulator["resources"]["limits"][KVM] == 1
    assert emulator["resources"]["requests"]["memory"] == "3584Mi"
    assert emulator["resources"]["limits"]["memory"] == "4Gi"
    assert "tls" not in {v["name"] for v in emulator["volumeMounts"]}
    for container in (bridge, viewer):
        assert KVM not in container["resources"]["limits"]
        assert all(v.get("subPath") != "home" for v in container["volumeMounts"])
        (package_volume,) = [
            v for v in container["volumeMounts"] if v["mountPath"] == "/packages"
        ]
        assert volumes[package_volume["name"]]["emptyDir"]["sizeLimit"] == "256Mi"
        assert package_volume["name"].startswith(container["name"] + "-")
    assert "tls" not in {v["name"] for v in viewer["volumeMounts"]}
    assert "viewer-tls" not in {v["name"] for v in bridge["volumeMounts"]}
    setup_mount = next(v for v in bridge["volumeMounts"] if v["name"] == "setup")
    assert setup_mount["readOnly"]
    assert (
        next(v for v in phone["volumes"] if v["name"] == "setup")["emptyDir"]["medium"]
        == "Memory"
    )
    configs = {o["metadata"]["name"] for o in objects if o["kind"] == "ConfigMap"}
    check = kinds["Job"]["spec"]["template"]["spec"]
    code = next(v for v in check["volumes"] if v["name"] == "code")
    assert code["configMap"]["name"].startswith("android-kvm-check-")
    assert configs == {code["configMap"]["name"]} | {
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


def test_temporary_kvm_check_uses_only_a_disposable_phone():
    policy, check = yaml.safe_load_all((ROOT / "kvm-check.yaml").read_text())
    name = "android-kvm-check"
    assert check["kind"] == "Job" and check["metadata"]["name"] == name + "-angle"
    job = check["spec"]
    assert job["activeDeadlineSeconds"] == 1800 and job["backoffLimit"] == 0
    pod = job["template"]["spec"]
    assert pod["restartPolicy"] == "Never" and not pod["automountServiceAccountToken"]
    assert pod["nodeSelector"]["kubernetes.io/hostname"] == "k3s-worker-6"
    assert not any(pod.get(key) for key in ("hostNetwork", "hostPID", "hostIPC"))
    assert job["template"]["metadata"]["labels"] == {"app": name}
    network = policy["spec"]
    assert network["podSelector"]["matchLabels"] == {"app": name}
    assert network["ingress"] == []
    _, prod = yaml.safe_load_all((ROOT / "network-policy.yaml").read_text())
    dns, public = network["egress"]
    assert dns == prod["spec"]["egress"][0]
    assert public["to"] == prod["spec"]["egress"][1]["to"]
    assert public["ports"] == [{"protocol": "TCP", "port": 443}]
    for volume in pod["volumes"]:
        if volume["name"] == "code":
            assert volume == {"name": "code", "configMap": {"name": name}}
        else:
            assert (
                set(volume) == {"name", "emptyDir"} and volume["emptyDir"]["sizeLimit"]
            )
    (runner,) = pod["containers"]
    assert runner["resources"]["limits"][KVM] == 1
    deployment = yaml.safe_load((ROOT / "deployment.yaml").read_text())
    image = deployment["spec"]["template"]["spec"]["containers"][0]["image"]
    for unit in pod["initContainers"] + pod["containers"]:
        assert unit["image"] == image and not unit.get("ports")
        context = unit["securityContext"]
        assert (
            not context["allowPrivilegeEscalation"]
            and context["readOnlyRootFilesystem"]
        )
        assert context["capabilities"]["drop"] == ["ALL"]
        assert not set(context["capabilities"].get("add", ())) - {"SETGID", "SETUID"}


@pytest.mark.parametrize(
    "event", ["ok", "existing", "anr", "offline", "prompt", "lost"]
)
def test_kvm_check_only_runs_on_the_new_install(event, monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    phone = lab.phone
    check = Mock()
    monkeypatch.setattr(lab, "wait_ready", check)
    monkeypatch.setattr(lab, "streaming_launch", Mock())
    monkeypatch.setattr(lab.time, "sleep", Mock())
    monkeypatch.setattr(
        phone, "installed", Mock(side_effect=[event == "existing", True])
    )
    monkeypatch.setattr(phone, "adb", Mock(return_value=b"Success"))
    monkeypatch.setattr(
        phone, "phone_health", Mock(return_value={"yuu_recent_exits": []})
    )
    monkeypatch.setattr(phone, "launch", Mock(return_value={"foreground": phone.YUU}))
    monkeypatch.setattr(
        phone,
        "ui",
        Mock(
            return_value=[
                {"text": "Welcome test label", "package": phone.YUU, "content-desc": ""}
            ]
        ),
    )
    foreground = "yuu" if event in ("ok", "lost") else event
    if event == "prompt":
        phone.launch.return_value = {"foreground": "unknown"}
    after_ui = "home" if event == "lost" else foreground
    monkeypatch.setattr(
        lab, "focus", Mock(side_effect=["home"] + [foreground] * 6 + [after_ui])
    )
    if event == "offline":
        check.side_effect = TimeoutError()
    if event == "ok":
        lab.exercise(proc, (tmp_path / "fake.apk",))
        phone.launch.assert_called_once_with("yuu")
        phone.adb.assert_called_with("shell", "am", "force-stop", phone.YUU)
        lab.streaming_launch.assert_called_once_with(proc)
        messages = capsys.readouterr().out
        assert "test label" not in messages and "welcome True" in messages
    else:
        with pytest.raises((RuntimeError, TimeoutError)):
            lab.exercise(proc, (tmp_path / "fake.apk",))
        lab.streaming_launch.assert_not_called()
        if event in {"anr", "prompt", "lost"}:
            phone.launch.assert_called_once_with("yuu")
            assert phone.adb.call_count == 1
        else:
            phone.adb.assert_not_called()
            phone.launch.assert_not_called()


def test_kvm_check_angle_isolated_arguments(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    original = lab.boot.ARGS.copy()
    before = lab.boot.CONFIG
    config, trial = lab.angle_settings()
    assert lab.boot.CONFIG == before
    assert "hw.gpu.mode=swangle" in config.splitlines()
    assert config.replace("hw.gpu.mode=swangle", "hw.gpu.mode=swiftshader") == before
    assert lab.boot.ARGS == original
    i = original.index("-gpu") + 1
    assert original[i] == "swiftshader"
    assert trial == original[:i] + ["swangle"] + original[i + 1 :]
    assert trial[trial.index("-accel") + 1] == "on"
    assert trial[trial.index("-feature") + 1] == "-Vulkan"
    monkeypatch.setattr(lab.boot, "CONFIG", config)
    with pytest.raises(RuntimeError):
        lab.angle_settings()
    monkeypatch.setattr(lab.boot, "CONFIG", before)
    monkeypatch.setattr(lab.boot, "ARGS", trial)
    with pytest.raises(RuntimeError):
        lab.angle_settings()


@pytest.mark.parametrize(
    "vulkan,renderer,expected",
    [
        (b"\n", b"GLES: OpenGL ES Translator (ANGLE (SwiftShader))", True),
        (b"ranchu\n", b"GLES: OpenGL ES Translator (ANGLE (SwiftShader))", False),
        (b"\n", b"GLES: SwiftShader OpenGL ES Translator", False),
        (b"\n", b"GLES: SwiftShader OpenGL ES Translator\nANGLE", False),
        (b"\n", b"GLES: OpenGL ES Translator (ANGLE)", False),
        (b"\n", b"unrelated ANGLE SwiftShader OpenGL ES", False),
        (b"\n", b"GLES: unknown renderer", False),
        (b"\n", b"SwiftShader", False),
    ],
)
def test_kvm_check_gles_evidence(
    monkeypatch, tmp_path, capsys, vulkan, renderer, expected
):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    adb = Mock(side_effect=[vulkan, renderer + b"\nprivate-marker"])
    monkeypatch.setattr(lab.phone, "adb", adb)
    if expected:
        lab.verify_gles()
        assert adb.call_args_list == [
            call("shell", "getprop", "ro.hardware.vulkan", timeout=8),
            call("shell", "dumpsys", "SurfaceFlinger", timeout=15),
        ]
    else:
        with pytest.raises(RuntimeError):
            lab.verify_gles()
    out = capsys.readouterr().out
    assert "private-marker" not in out
    assert ("ANGLE-GLES-ready" in out) == expected


def test_kvm_check_stops_when_adb_setup_is_needed(monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    clock = Mock()
    clock.monotonic.side_effect = [0, 1, 421, 421]
    monkeypatch.setattr(lab, "time", clock)
    monkeypatch.setattr(lab.phone, "adb", Mock(side_effect=lab.phone.Refused()))
    with pytest.raises(TimeoutError):
        lab.wait_ready(proc)
    lab.phone.adb.assert_called_once_with(
        "shell", "getprop", "sys.boot_completed", timeout=4
    )
    assert "adb-setup-unavailable" in capsys.readouterr().out


def test_kvm_check_resets_focus_after_prompt(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    clock = Mock()
    clock.monotonic.side_effect = [10.0, 20.0]
    monkeypatch.setattr(lab, "time", clock)
    monkeypatch.setattr(lab, "report", Mock())
    monkeypatch.setattr(lab.phone, "ui", Mock(return_value=[]))
    monkeypatch.setattr(
        lab.phone, "launch", Mock(return_value={"foreground": lab.phone.YUU})
    )
    monkeypatch.setattr(
        lab, "focus", Mock(side_effect=["home", "yuu", "prompt"] + ["yuu"] * 5)
    )
    assert lab.launch(proc, "stream") == 20.0
    proc.poll.return_value = -11
    with pytest.raises(RuntimeError):
        lab.shutdown(proc)
    proc.terminate.assert_not_called()


def test_kvm_check_rejects_an_inflight_prompt_frame(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    clock = Mock()
    clock.monotonic.side_effect = [8.0, 12.0, 13.0]
    monkeypatch.setattr(lab, "time", clock)
    monkeypatch.setattr(lab, "report", Mock())
    monkeypatch.setattr(lab.viewer, "FRAME", 3)
    pipe = Mock()
    pipe.read.side_effect = [lab.viewer.HEADER[:1], lab.viewer.HEADER[1:], b"abc", b""]
    frames = lab.Frames()
    frames.drain(pipe)
    assert frames.count == 1 and frames.first.is_set() and frames.clean_eof
    assert frames.last_started == 8.0
    with pytest.raises(RuntimeError):
        lab.verify_stream(10, frames.last_started, 124, 121, clean_eof=True)


@pytest.mark.parametrize("tail", [b"bad", None])
def test_kvm_check_rejects_truncation_at_natural_expiry(monkeypatch, tmp_path, tail):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    monkeypatch.setattr(lab.viewer, "FRAME", 3)
    frame = lab.viewer.HEADER + b"abc"
    data = frame + (lab.viewer.HEADER + b"ab" if tail is None else tail)
    frames = lab.Frames()
    frames.drain(io.BytesIO(data))
    assert frames.count == 1 and not frames.clean_eof
    with pytest.raises(RuntimeError):
        lab.verify_stream(0, frames.last_started, 124, 121, clean_eof=frames.clean_eof)


def test_kvm_check_needs_a_frame_after_verified_focus(monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    with pytest.raises(RuntimeError):
        lab.verify_stream(10, 9, 124, 121, clean_eof=True)
    with pytest.raises(RuntimeError):
        lab.verify_stream(10, 21, 124, 32, clean_eof=True)
    with pytest.raises(RuntimeError):
        lab.verify_stream(10, 21, 124, 121, clean_eof=False)
    with pytest.raises(RuntimeError):
        lab.verify_stream(10, 21, 0, 121, clean_eof=True)
    lab.verify_stream(10, 21, 124, 121, clean_eof=True)
    assert "capture-expired" in capsys.readouterr().out


@pytest.mark.parametrize("tail", [b"", b"bad"])
def test_kvm_check_waits_for_reconnected_capture_exit(monkeypatch, tmp_path, tail):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    clock = Mock()
    clock.monotonic.side_effect = [1, 2, 3, 123, 124, 125, 126]
    monkeypatch.setattr(lab, "time", clock)
    monkeypatch.setattr(lab, "report", Mock())
    monkeypatch.setattr(lab, "focus", Mock(return_value="yuu"))
    monkeypatch.setattr(lab, "launch", Mock())
    monkeypatch.setattr(lab.viewer, "FRAME", 3)
    capture = MagicMock()
    capture.__enter__.return_value = capture
    capture.poll.side_effect = [None, 124]
    capture.wait.return_value = 124
    capture.stdout = io.BytesIO(lab.viewer.HEADER + b"abc" + tail)
    monkeypatch.setattr(lab.subprocess, "Popen", Mock(return_value=capture))
    if tail:
        with pytest.raises(RuntimeError):
            lab.capture_session(proc, reconnect=True)
    else:
        lab.capture_session(proc, reconnect=True)
    capture.wait.assert_called_once()
    capture.terminate.assert_not_called()
    lab.launch.assert_not_called()


@pytest.mark.parametrize("focus_time", [10, 130])
def test_kvm_check_static_first_display_still_needs_fresh_capture(
    monkeypatch, tmp_path, focus_time
):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    clock = Mock()
    # First header blocks from t=2 until after focus at t=10. Only the
    # second capture can unambiguously prove fresh output on this static UI.
    clock.monotonic.side_effect = [1, 2, 123, 124, 125, 200, 201, 202, 323, 324, 325]
    monkeypatch.setattr(lab, "time", clock)
    monkeypatch.setattr(lab, "report", Mock())
    monkeypatch.setattr(lab.phone, "gesture", Mock())
    monkeypatch.setattr(lab.phone, "adb", Mock(return_value=b"mWakefulness=Awake"))
    monkeypatch.setattr(lab, "focus", Mock(return_value="yuu"))
    monkeypatch.setattr(lab, "launch", Mock(return_value=focus_time))
    monkeypatch.setattr(lab.viewer, "FRAME", 3)
    captures = [MagicMock(), MagicMock()]
    for capture in captures:
        capture.__enter__.return_value = capture
        capture.poll.side_effect = [None, 124]
        capture.wait.return_value = 124
        capture.stdout = io.BytesIO(lab.viewer.HEADER + b"abc")
    monkeypatch.setattr(lab.subprocess, "Popen", Mock(side_effect=captures))
    if focus_time == 130:
        with pytest.raises(RuntimeError):
            lab.streaming_launch(proc)
        lab.subprocess.Popen.assert_called_once()
        return
    lab.streaming_launch(proc)
    lab.launch.assert_called_once_with(proc, "stream")
    assert lab.phone.gesture.call_args_list == [call("wake", []), call("wake", [])]
    for capture in captures:
        capture.wait.assert_called_once()
    lab.report.assert_any_call("frame-timing-unconfirmed")
    lab.report.assert_any_call("reconnect")
    lab.report.assert_any_call("frame-after-focus")


def test_kvm_check_wakes_and_uses_snapshots_only_for_no_output(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    monkeypatch.setattr(
        lab.phone, "adb", Mock(return_value=b"mWakefulness=Asleep\nprivate-example")
    )
    monkeypatch.setattr(lab.phone, "gesture", Mock())
    monkeypatch.setattr(lab, "capture_session", Mock(side_effect=lab.NoOutput))
    monkeypatch.setattr(lab, "snapshot_session", Mock())
    lab.streaming_launch(proc)
    assert lab.phone.gesture.call_args_list == [call("wake", []), call("wake", [])]
    assert lab.snapshot_session.call_args_list == [
        call(proc, reconnect=False),
        call(proc, reconnect=True),
    ]
    assert "private-example" not in capsys.readouterr().out
    lab.snapshot_session.reset_mock()
    lab.capture_session.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        lab.streaming_launch(proc)
    lab.snapshot_session.assert_not_called()


@pytest.mark.parametrize("reconnect", [True, False])
def test_kvm_check_snapshot_uses_real_frame_parser_and_never_relaunches(
    monkeypatch, tmp_path, reconnect
):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    proc = Mock()
    proc.poll.return_value = None
    raw = b"\xd0\x02\0\0\0\x05\0\0\x01" + bytes(lab.viewer.RAW_SIZE - 9)
    monkeypatch.setattr(lab.phone, "adb", Mock(return_value=raw))
    monkeypatch.setattr(lab, "focus", Mock(return_value="yuu"))
    monkeypatch.setattr(lab, "launch", Mock(return_value=0))
    lab.snapshot_session(proc, reconnect=reconnect)
    assert lab.phone.adb.call_count >= 2
    for action in lab.phone.adb.call_args_list:
        assert action.args == ("shell", "-T", "screencap")
    if reconnect:
        lab.launch.assert_not_called()
    else:
        lab.launch.assert_called_once_with(proc, "stream")
    lab.phone.adb.return_value = b"short"
    lab.launch.reset_mock()
    with pytest.raises(lab.viewer.Denied):
        lab.snapshot_session(proc, reconnect=reconnect)
    lab.launch.assert_not_called()


@pytest.mark.parametrize("partial", ["none", "first", "late"])
def test_kvm_check_only_silent_running_capture_can_use_snapshots(
    monkeypatch, tmp_path, partial
):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import kvm_check as lab

    frames = lab.Frames()
    if partial == "first":
        frames.started.set()
    monkeypatch.setattr(lab, "Frames", Mock(return_value=frames))
    monkeypatch.setattr(lab.viewer, "FIRST_FRAME_TIMEOUT", 0)
    monkeypatch.setattr(frames.first, "wait", Mock(return_value=False))
    monkeypatch.setattr(lab, "launch", Mock())
    thread = Mock()
    thread.is_alive.side_effect = [True, True, False]

    def finish_reader(_timeout):
        if partial == "late":
            frames.started.set()
        frames.clean_eof = partial == "none"

    thread.join.side_effect = finish_reader
    monkeypatch.setattr(lab.threading, "Thread", Mock(return_value=thread))
    capture = MagicMock()
    capture.__enter__.return_value = capture
    capture.poll.return_value = None
    monkeypatch.setattr(lab.subprocess, "Popen", Mock(return_value=capture))
    with pytest.raises(lab.NoOutput if partial == "none" else RuntimeError):
        lab.capture_session(Mock(), reconnect=False)
    lab.launch.assert_not_called()
    capture.terminate.assert_called_once()
    thread.join.assert_called_once()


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
    assert "hw.ramSize=2560" in (data.parent / "config.ini").read_text().splitlines()
    assert not (home / "initial-setup").exists()
    run.assert_called_once_with([boot.ADB, "start-server"], check=True, timeout=15)
    assert not {"-wipe-data", "-writable-system", "-no-auth"} & set(boot.ARGS)
    assert boot.ARGS[boot.ARGS.index("-accel") + 1] == "on"
    assert boot.ARGS[boot.ARGS.index("-gpu") + 1] == "swiftshader"
    assert "hw.gpu.mode=swiftshader" in boot.CONFIG.splitlines()
    assert boot.ARGS[boot.ARGS.index("-feature") + 1] == "-Vulkan"
    assert "-no-snapshot" in boot.ARGS
    profile = home / "avd/phone.ini"
    assert "target=android-36.1" in profile.read_text()
    profile.write_text("target=android-34\n")
    with pytest.raises(SystemExit, match="different or unidentified"):
        boot.prepare(tmp_path)
    assert (
        data.read_bytes() == b"state" and profile.read_text() == "target=android-34\n"
    )


COLLISION = b"FATAL | Running multiple emulators with the same AVD is an experimental feature.\n"


@pytest.fixture
def restarting_phone(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    import boot

    monkeypatch.setattr(boot, "SDK", tmp_path / "sdk")
    image = boot.SDK / boot.IMAGE / "system.img"
    image.parent.mkdir(parents=True)
    image.touch()
    avd = tmp_path / ".android/avd/phone.avd"
    avd.mkdir(parents=True)
    (avd.parent / "phone.ini").write_text(f"target={boot.TARGET}\n")
    (tmp_path / ".android/adbkey").touch()
    (avd / "multiinstance.lock").touch()
    (avd / "hardware-qemu.ini.lock").write_bytes(b"17\x00")
    (avd / "userdata-qemu.img").write_bytes(b"persistent")
    monkeypatch.setattr(boot, "SETUP", tmp_path / "setup.sock")
    monkeypatch.setattr(boot, "PENDING", tmp_path / "initial-setup")
    monkeypatch.setattr(boot.subprocess, "run", Mock())
    monkeypatch.setattr(boot.signal, "signal", Mock())
    monkeypatch.setattr(boot.os, "getpid", lambda: 101)
    monkeypatch.setattr(boot.os, "kill", Mock(side_effect=ProcessLookupError))

    def child(pid, returncode, output):
        proc = MagicMock(pid=pid, stdout=io.BytesIO(output))
        proc.__enter__.return_value = proc
        proc.wait.return_value = returncode
        return proc

    first = child(17, 1, COLLISION)
    second = child(18, 0, b"Boot completed in 22500 ms\n")
    monkeypatch.setattr(boot.subprocess, "Popen", Mock(side_effect=[first, second]))
    return boot, avd, first, second


@pytest.mark.parametrize("ids", [(16, 17), (12, 19)])
def test_avoid_helper_pid_collision_before_adb(
    tmp_path, restarting_phone, monkeypatch, ids
):
    boot, avd, _, normal = restarting_phone
    lock = avd / "hardware-qemu.ini.lock"
    original = lock.stat()
    monkeypatch.setattr(boot.os, "getpid", lambda: 1)
    children = [Mock(pid=pid) for pid in ids]
    for child in children:
        child.wait.return_value = 0
    boot.subprocess.Popen.side_effect = [*children, normal]

    def adb(*args, **kwargs):
        # ADB can take the previous emulator's PID unless allocation has
        # already passed it. The SDK also considers live thread IDs busy.
        for child in children:
            child.wait.assert_called_once_with()
        with (
            (avd / "multiinstance.lock").open() as kernel,
            pytest.raises(BlockingIOError),
        ):
            fcntl.flock(kernel, fcntl.LOCK_EX | fcntl.LOCK_NB)

    boot.subprocess.run.side_effect = adb
    boot.start_phone(tmp_path)
    assert [c.args for c in boot.subprocess.Popen.call_args_list] == [
        (["/usr/bin/true"],),
        (["/usr/bin/true"],),
        (boot.ARGS,),
    ]
    assert boot.os.kill.call_args_list == [call(17, 0), call(17, 0)]
    assert lock.stat().st_ino == original.st_ino
    assert lock.read_bytes() == b"17\x00"


@pytest.mark.parametrize(
    "case", ["live", "permission", "new_owner", "replaced", "failed", "limit"]
)
def test_never_advance_past_ambiguous_marker(
    tmp_path, restarting_phone, monkeypatch, case
):
    boot, avd, _, _ = restarting_phone
    lock = avd / "hardware-qemu.ini.lock"
    monkeypatch.setattr(boot.os, "getpid", lambda: 1)
    child = Mock(pid=17)
    child.wait.return_value = 0
    boot.subprocess.Popen.side_effect = None
    boot.subprocess.Popen.return_value = child
    if case == "live":
        boot.os.kill.side_effect = [None]
    elif case == "permission":
        boot.os.kill.side_effect = PermissionError
    elif case == "new_owner":
        boot.os.kill.side_effect = [ProcessLookupError, None]
    elif case == "replaced":

        def replace_marker():
            replacement = avd / "new"
            replacement.write_bytes(lock.read_bytes())
            replacement.replace(lock)
            return 0

        child.wait.side_effect = replace_marker
    elif case == "failed":
        child.wait.return_value = 1
    else:
        child.pid = 2
    with pytest.raises(SystemExit):
        boot.start_phone(tmp_path)
    assert 0 <= boot.subprocess.Popen.call_count <= boot.STARTUP_PID_LIMIT
    if case in ("live", "permission"):
        boot.subprocess.Popen.assert_not_called()
    assert not (avd / "config.ini").exists()
    boot.subprocess.run.assert_not_called()
    assert lock.read_bytes() == b"17\x00"


def test_large_marker_does_not_trigger_pid_allocation(
    tmp_path, restarting_phone, monkeypatch
):
    boot, avd, _, normal = restarting_phone
    monkeypatch.setattr(boot.os, "getpid", lambda: 1)
    (avd / "hardware-qemu.ini.lock").write_bytes(b"9999999999\x00")
    boot.subprocess.Popen.side_effect = [normal]
    boot.start_phone(tmp_path)
    boot.subprocess.Popen.assert_called_once()
    boot.os.kill.assert_not_called()


def test_recycled_pid_retries_once_under_the_same_writer_lock(
    tmp_path, restarting_phone, capsys
):
    boot, avd, first, second = restarting_phone
    lock = avd / "hardware-qemu.ini.lock"
    inode = lock.stat().st_ino

    def second_start(*args, **kwargs):
        first.wait.assert_called_once_with()
        with pytest.raises(SystemExit, match="in use"):
            boot.start_phone(tmp_path)
        return second

    second.__enter__.side_effect = second_start
    boot.start_phone(tmp_path)
    boot.subprocess.run.assert_called_once_with(
        [boot.ADB, "start-server"], check=True, timeout=15
    )
    assert [c.args for c in boot.subprocess.Popen.call_args_list] == [(boot.ARGS,)] * 2
    assert lock.stat().st_ino == inode and lock.read_bytes() == b"17\x00"
    assert (avd / "userdata-qemu.img").read_bytes() == b"persistent"
    assert not boot.PENDING.exists()
    output = capsys.readouterr().out
    assert "recycled" in output and "Android booted" in output
    assert "experimental feature" not in output


def test_native_crash_reports_only_fixed_diagnostics(
    tmp_path, restarting_phone, capsys
):
    boot, avd, first, _ = restarting_phone
    first.stdout = io.BytesIO(
        b"Boot completed in 500 ms\n"
        b"ERROR | gfxstream: restricted payload\n"
        b"ERROR | Vulkan: restricted payload\n"
        b"ERROR | ADB: restricted payload\n"
        b"PANIC | restricted payload\n"
    )
    first.wait.return_value = -11
    with pytest.raises(SystemExit, match=r"status -11 \(SIGSEGV\)"):
        boot.start_phone(tmp_path)
    assert boot.subprocess.Popen.call_count == 1
    assert (avd / "userdata-qemu.img").read_bytes() == b"persistent"
    log = capsys.readouterr()
    assert not log.err and "restricted" not in log.out
    assert log.out.count("SDK graphics error.") == 2
    assert log.out.count("SDK ADB error.") == 1
    assert log.out.count("SDK error.") == 1


@pytest.mark.parametrize(
    "case",
    [
        "foreign",
        "malformed",
        "absent",
        "changed",
        "same_pid_replaced",
        "still_live",
        "code",
        "booted",
        "other",
        "term",
        "busy",
    ],
)
def test_never_retry_an_unverified_or_interrupted_start(
    tmp_path, restarting_phone, case, capsys
):
    boot, avd, first, _ = restarting_phone
    lock = avd / "hardware-qemu.ini.lock"
    if case == "foreign":
        lock.write_bytes(b"23\x00")
    if case == "malformed":
        lock.write_bytes(b"17\x00unknown")
    if case == "absent":
        lock.unlink()
    if case == "changed":

        def change_owner():
            lock.write_bytes(b"22\x00")
            return 1

        first.wait.side_effect = change_owner
    if case == "same_pid_replaced":

        def replace_marker():
            replacement = avd / "new"
            replacement.write_bytes(lock.read_bytes())
            replacement.replace(lock)
            return 1

        first.wait.side_effect = replace_marker
    if case == "still_live":
        boot.os.kill.side_effect = [None]
    if case == "code":
        first.wait.return_value = 2
    if case == "booted":
        first.stdout = io.BytesIO(b"Boot completed in 23 ms\n" + COLLISION)
    if case == "other":
        first.stdout = io.BytesIO(b"FATAL | unexpected diagnostic payload\n")
    if case == "term":

        def lines():
            boot.signal.signal.call_args.args[1](boot.signal.SIGTERM, None)
            yield COLLISION

        first.stdout = lines()
    with (avd / "multiinstance.lock").open() as kernel:
        if case == "busy":

            def occupy():
                fcntl.flock(kernel, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return 1

            first.wait.side_effect = occupy
        with pytest.raises(SystemExit):
            boot.start_phone(tmp_path)
    assert boot.subprocess.Popen.call_count == 1
    assert "unexpected diagnostic payload" not in capsys.readouterr().out


def test_never_prepare_an_in_use_avd(tmp_path, restarting_phone):
    boot, avd, _, _ = restarting_phone
    with (avd / "multiinstance.lock").open() as kernel:
        fcntl.flock(kernel, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SystemExit, match="in use"):
            boot.start_phone(tmp_path)
    assert not (avd / "config.ini").exists()
    boot.subprocess.run.assert_not_called()
    boot.subprocess.Popen.assert_not_called()


def test_sdk_lock_held_during_prepare_and_released_for_the_sdk(
    tmp_path, restarting_phone
):
    boot, avd, _, normal = restarting_phone
    with (avd / "multiinstance.lock").open() as direct:

        def verify_exclusion(*args, **kwargs):
            with pytest.raises(BlockingIOError):
                fcntl.flock(direct, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def acquire_as_sdk(*args, **kwargs):
            fcntl.flock(direct, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return normal

        boot.subprocess.run.side_effect = verify_exclusion
        boot.subprocess.Popen.side_effect = acquire_as_sdk
        boot.start_phone(tmp_path)
        boot.subprocess.run.assert_called_once()
        boot.subprocess.Popen.assert_called_once()


def test_pid_conflict_is_never_retried_twice(tmp_path, restarting_phone):
    boot, _, _, second = restarting_phone
    second.pid = 17
    second.stdout = io.BytesIO(COLLISION)
    second.wait.return_value = 1
    with pytest.raises(SystemExit, match="status 1"):
        boot.start_phone(tmp_path)
    assert boot.subprocess.Popen.call_count == 2


@pytest.mark.parametrize("filename", ["multiinstance.lock", "hardware-qemu.ini.lock"])
def test_recovery_does_not_follow_lock_symlinks(tmp_path, restarting_phone, filename):
    boot, avd, _, _ = restarting_phone
    lock = avd / filename
    lock.unlink()
    lock.symlink_to(avd / "userdata-qemu.img")
    with pytest.raises(OSError):
        boot.start_phone(tmp_path)
    assert not (avd / "config.ini").exists()
    boot.subprocess.run.assert_not_called()
    boot.subprocess.Popen.assert_not_called()


def test_ordinary_start_needs_no_previous_lock_files(tmp_path, restarting_phone):
    boot, avd, _, normal = restarting_phone
    (avd / "multiinstance.lock").unlink()
    (avd / "hardware-qemu.ini.lock").unlink()
    boot.subprocess.Popen.side_effect = [normal]
    boot.start_phone(tmp_path)
    boot.subprocess.run.assert_called_once_with(
        [boot.ADB, "start-server"], check=True, timeout=15
    )
    boot.subprocess.Popen.assert_called_once()


@pytest.mark.parametrize(
    "failure", ["redirect", "range", "length", "ignored", "eof", None]
)
def test_sdk_resume_is_bounded_and_exact(tmp_path, monkeypatch, failure):
    monkeypatch.syspath_prepend(str(ROOT))
    import system_image as sdk

    monkeypatch.setattr(sdk, "SIZE", 7)
    calls: list[Mock] = []

    def https(host, timeout, context):
        assert host == "dl.google.com" and timeout <= 45
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        conn = Mock()
        reply = conn.getresponse.return_value
        if not calls:
            reply.status = 302 if failure == "redirect" else 200
            reply.getheader.side_effect = {"Content-Length": "7"}.get
            reply.read1 = io.BytesIO(b"abc").read1
        else:
            reply.status = 200 if failure == "ignored" else 206
            reply.getheader.side_effect = {
                "Content-Length": "3" if failure == "length" else "4",
                "Content-Range": "bytes 2-5/7" if failure == "range" else "bytes 3-6/7",
            }.get
            reply.read1 = io.BytesIO(b"" if failure == "eof" else b"defg").read1
        calls.append(conn)
        return conn

    monkeypatch.setattr(sdk.http.client, "HTTPSConnection", https)
    path = tmp_path / "sdk.zip"
    if failure:
        with pytest.raises(ConnectionError if failure == "eof" else ValueError):
            sdk.fetch(path)
        assert len(calls) == {"redirect": 1, "eof": 6}.get(failure, 2)
    else:
        sdk.fetch(path)
        assert path.read_bytes() == b"abcdefg"
        assert len(calls) == 2
    for index, conn in enumerate(calls):
        headers = {"Accept-Encoding": "identity"}
        if index:
            headers["Range"] = "bytes=3-"
        conn.request.assert_called_once_with("GET", sdk.ARCHIVE, headers=headers)
        conn.close.assert_called_once_with()


@pytest.mark.parametrize("reason", ["digest", "entry", "missing", None])
def test_system_image_only_publishes_verified_sdk_files(tmp_path, monkeypatch, reason):
    monkeypatch.syspath_prepend(str(ROOT))
    import system_image as sdk

    manifest = (ROOT / "deployment.yaml").read_text()
    assert f"sdk/{sdk.SHA256}/x86_64" in manifest
    assert sdk.HOST == "dl.google.com" and len(bytes.fromhex(sdk.SHA256)) == 32
    sdk_archive = io.BytesIO()
    with zipfile.ZipFile(sdk_archive, "w") as z:
        for name in sdk.REQUIRED:
            if reason == "missing" and name == "system.img":
                continue
            z.writestr(f"x86_64/{name}", name)
        if reason == "entry":
            z.writestr("x86_64/../../escape", "bad")
    package = sdk_archive.getvalue()
    digest = hashlib.sha256(package).hexdigest()
    monkeypatch.setattr(sdk, "ROOT", tmp_path)
    monkeypatch.setattr(sdk, "SIZE", len(package))
    monkeypatch.setattr(sdk, "SHA256", digest if reason != "digest" else "0" * 64)
    fetch = Mock(side_effect=lambda path: path.write_bytes(package))
    monkeypatch.setattr(sdk, "fetch", fetch)
    if reason:
        with pytest.raises(ValueError):
            sdk.prepare()
        assert not (tmp_path / sdk.SHA256).exists()
        assert not (tmp_path / "escape").exists()
    else:
        (tmp_path / "pending").mkdir()
        (tmp_path / "pending/sdk.zip").write_bytes(b"interrupted")
        sdk.prepare()
        sdk.prepare()
        fetch.assert_called_once()
        assert (tmp_path / digest / "x86_64/system.img").read_text() == "system.img"
        assert not (tmp_path / digest / "sdk.zip").exists()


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
    for cmd in (
        ["store"],
        ["yuu"],
        ["ui"],
        ["screen"],
        ["tap", 1, 2],
        ["resume"],
        ["yuu-apk"],
        ["yuu-status"],
        ["health"],
    ):
        with pytest.raises(control.Refused, match="Private mode"):
            control.dispatch(cmd)
    adb.assert_not_called()
    control.private_mode("resume")
    adb.side_effect = [
        b"16\n",
        b"1\n",
        b"package:com.android.vending\n",
        b"package:com.yuurewards.app.other\n",
    ]
    status = control.dispatch(["status"])
    assert status["android_version"] == "16"
    assert status["booted"] and status["play_store"] and not status["yuu"]
    adb.side_effect = [b"unexpected data"]
    with pytest.raises(control.Refused, match="Android version"):
        control.dispatch(["status"])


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


@pytest.mark.parametrize("timeout", [False, True])
def test_health_only_returns_bounded_metrics_and_exact_main_process(
    control, monkeypatch, timeout
):
    exits = b"""ApplicationExitInfo #0:
        process=com.yuurewards.app:secondary reason=1 (EXIT_SELF)
        process=com.yuurewards.app.fake reason=2 (SIGNALED)
        process=com.yuurewards.app reason=7 (INITIALIZATION FAILURE)
        description=private data that must not be returned
        process=com.yuurewards.app reason=3 (LOW_MEMORY)
        process=com.yuurewards.app reason=99 (UNKNOWN)
        process=com.yuurewards.app reason=4 (APP CRASH)
    """
    pressure = b"some avg10=5.56 avg60=2.28\nfull avg10=4.55 avg60=2.27\n"
    adb = Mock(
        side_effect=[
            b"mCurrentFocus=Window{u u0 com.yuurewards.app/.Main}",
            exits,
            b"MemAvailable:  1048576 kB\n",
            pressure * 3,
            b"141.17 180.37\n",
            b"3.12 1.15 0.26 4/1234 1337\n",
        ]
    )
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["health"]) == {
        "yuu_foreground": True,
        "yuu_anr_dialog": False,
        "uptime_s": 141,
        "load_1m": 3.12,
        "yuu_recent_exits": ["initialization_failed", "low_memory", "other"],
        "available_mib": 1024,
        "pressure_10s_pct": {"io": 5.56, "cpu": 5.56, "memory": 5.56},
    }
    assert adb.call_args_list[1] == call(
        "shell", "dumpsys", "activity", "exit-info", control.YUU, timeout=3
    )
    assert adb.call_count == 6
    assert all(c.kwargs == {"timeout": 3} for c in adb.call_args_list)
    assert adb.call_args_list[-2:] == [
        call("shell", "cat", "/proc/uptime", timeout=3),
        call("shell", "cat", "/proc/loadavg", timeout=3),
    ]
    adb.side_effect = [
        b"mCurrentFocus=Window{u u0 other.private/.Account}",
        b"",
        b"",
        subprocess.TimeoutExpired("cat", 3)
        if timeout
        else control.Refused("restricted"),
        b"12.34 56.00\nprivate details\n",
        b"NaN 1.15 0.26 4/1234 1337\n",
    ]
    assert control.dispatch(["health"]) == {
        "yuu_foreground": False,
        "yuu_anr_dialog": False,
        "uptime_s": None,
        "load_1m": None,
        "yuu_recent_exits": [],
        "available_mib": None,
        "pressure_10s_pct": None,
    }


def test_health_keeps_other_metrics_during_a_window_transition(control, monkeypatch):
    unavailable = control.Refused("offline")
    adb = Mock(
        side_effect=[
            b"mCurrentFocus=null\n",
            b"  process=com.yuurewards.app reason=7 (INITIALIZATION FAILURE)\n",
            b"MemAvailable: 524288 kB\n",
            unavailable,
            b"100.01 10.77\n",
            unavailable,
        ]
    )
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["health"]) == {
        "yuu_foreground": None,
        "yuu_anr_dialog": None,
        "uptime_s": 100,
        "load_1m": None,
        "yuu_recent_exits": ["initialization_failed"],
        "available_mib": 512,
        "pressure_10s_pct": None,
    }
    adb.side_effect = [unavailable] * 6
    assert all(value is None for value in control.dispatch(["health"]).values())


@pytest.mark.parametrize(
    "process,expected",
    [
        (b"com.yuurewards.app", True),
        (b"com.yuurewards.app:another", None),
        (b"com.yuurewards.app.fake", None),
        (b"com.yuurewards.app/location", None),
        (b"com.yuurewards.app EXITING", None),
        (b"unrelated", None),
    ],
)
def test_unresponsive_dialog_is_only_a_diagnostic(
    control, monkeypatch, process, expected
):
    window = (
        b"  mCurrentFocus=Window{f31e9a1 u0 Application Not Responding: "
        + process
        + b"}\n"
    )
    adb = Mock(side_effect=[window, b"", b"", b"", b"", b""])
    monkeypatch.setattr(control, "adb", adb)
    health = control.dispatch(["health"])
    assert health["yuu_anr_dialog"] is expected
    assert health["yuu_foreground"] is None
    assert process.decode() not in json.dumps(health)
    adb.reset_mock()
    adb.side_effect = None
    adb.return_value = window
    for action in (["tap", 1, 2], ["home"], ["screen"], ["ui"]):
        with pytest.raises(control.Refused):
            control.dispatch(action)
    assert adb.call_args_list == [call("shell", "dumpsys", "window", "displays")] * 4


def test_yuu_dialog_does_not_authorize_another_displays_activity(control, monkeypatch):
    dialogs = (
        b"  mCurrentFocus=Window{f31e9a1 u0 Application Not Responding: com.yuurewards.app}\n"
        b"  mCurrentFocus=Window{128af38 u0 com.yuurewards.app/.Main}\n"
    )
    adb = Mock(return_value=dialogs)
    monkeypatch.setattr(control, "adb", adb)
    with pytest.raises(control.YuuNotResponding):
        control.dispatch(["tap", 41, 12])
    adb.assert_called_once_with("shell", "dumpsys", "window", "displays")


def test_package_check_respects_pause_after_adb_error(control, monkeypatch):
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 1, b"", b"offline"),
            subprocess.CompletedProcess([], 0, b"package:com.yuurewards.app\n", b""),
        ]
    )
    monkeypatch.setattr(control.subprocess, "run", run)
    assert control.dispatch(["yuu-status"]) == {"pending": True}
    control.private_mode("pause")
    with pytest.raises(control.Refused, match="Private mode"):
        control.dispatch(["yuu-status"])
    assert run.call_count == 1
    control.private_mode("resume")
    assert control.dispatch(["yuu-status"]) == {"yuu": True}
    for query in run.call_args_list:
        assert query.args[0][-5:] == ["shell", "pm", "list", "packages", control.YUU]


@pytest.mark.parametrize(
    "focus", [b"mCurrentFocus=null\n", subprocess.TimeoutExpired("window", 20)]
)
def test_missing_focus_after_launch_does_not_repeat_the_intent(
    control, monkeypatch, focus
):
    adb = Mock(side_effect=[b"com.yuurewards.app/.Main\n", b"Status: ok\n", focus])
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["yuu"]) == {"requested": "yuu", "foreground": "unknown"}
    assert adb.call_count == 3
    assert sum(c.args[:3] == ("shell", "am", "start") for c in adb.call_args_list) == 1
    adb.side_effect = [b"Status: ok\n", b"mCurrentFocus=null\n"]
    with pytest.raises(control.Refused):
        control.dispatch(["store"])


def test_yuu_launch_resolves_the_packages_own_launcher(control, monkeypatch):
    component = "com.yuurewards.app/com.dfg.anfield.activity.SplashActivity"
    adb = Mock(
        side_effect=[
            f"priority=0 isDefault=false\n{component}\n".encode(),
            b"Status: ok\n",
            b"mCurrentFocus=Window{123 u0 " + component.encode() + b"}",
        ]
    )
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["yuu"]) == {
        "requested": "yuu",
        "foreground": "com.yuurewards.app",
    }
    intent = (
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.LAUNCHER",
    )
    assert adb.call_args_list[:2] == [
        call(
            "shell",
            "cmd",
            "package",
            "resolve-activity",
            "--brief",
            *intent,
            "-p",
            control.YUU,
        ),
        call("shell", "am", "start", "-W", *intent, "-n", component),
    ]


@pytest.mark.parametrize(
    "component",
    [
        b"",
        b"No activity found",
        b"com.yuurewards.app.fake/.Main",
        b"com.yuurewards.app/.Main;id",
        b"com.yuurewards.app/.Main$env",
        b"com.yuurewards.app//Main",
        b"com.yuurewards.app/" + b"a" * 500,
    ],
)
def test_yuu_launch_rejects_an_invalid_or_foreign_activity(
    control, monkeypatch, component
):
    adb = Mock(return_value=component)
    monkeypatch.setattr(control, "adb", adb)
    with pytest.raises(control.Refused, match="launcher"):
        control.dispatch(["yuu"])
    assert adb.call_count == 1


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


@pytest.mark.parametrize("reason", [socket.EAI_NONAME, socket.EAI_AGAIN])
def test_operator_waits_for_dns_before_single_send(monkeypatch, capsys, reason):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    tls = MagicMock()
    monkeypatch.setattr(client, "identity_context", lambda: tls)
    raw = MagicMock()
    connect = Mock(
        side_effect=[socket.gaierror(reason, "private"), ConnectionRefusedError(), raw]
    )
    monkeypatch.setattr(client.socket, "create_connection", connect)
    pause = Mock()
    monkeypatch.setattr(client.time, "sleep", pause)
    conn = tls.wrap_socket.return_value.__enter__.return_value
    conn.makefile.return_value.__enter__.return_value.readline.return_value = (
        b'{"result":{"private":true,"operator_requested":true}}\n'
    )
    assert client.command("operator") == {"private": True, "operator_requested": True}
    assert connect.call_count == 3 and pause.call_count == 2
    tls.wrap_socket.assert_called_once_with(
        raw.__enter__.return_value, server_hostname=client.SERVER_NAME
    )
    conn.sendall.assert_called_once_with(b'["operator"]\n')
    err = capsys.readouterr().err
    assert "等待" in err and "private" not in err


def test_operator_wait_is_bounded_and_never_arms_after_timeout(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    tls = MagicMock()
    monkeypatch.setattr(client, "identity_context", lambda: tls)
    connect = Mock(side_effect=socket.gaierror(socket.EAI_NONAME, "private"))
    monkeypatch.setattr(client.socket, "create_connection", connect)
    clock = [0.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: clock[0])

    def advance(delay):
        assert 0 < delay <= 10
        clock[0] += delay
        assert clock[0] <= 300

    monkeypatch.setattr(client.time, "sleep", advance)
    with pytest.raises(client.ToolError, match="尚未.*就緒"):
        client.command("operator")
    assert clock[0] == 300 and connect.call_count <= 61
    tls.wrap_socket.assert_not_called()


def test_operator_abandons_a_blocked_lookup_and_closes_late_socket(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    tls = MagicMock()
    monkeypatch.setattr(client, "identity_context", lambda: tls)
    monkeypatch.setattr(client, "OPERATOR_WAIT", 0.1)
    blocked = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    raw = Mock()
    raw.close.side_effect = closed.set

    def dial(*args, **kwargs):
        blocked.set()
        assert release.wait(2)
        return raw

    monkeypatch.setattr(client.socket, "create_connection", dial)
    try:
        with pytest.raises(client.ToolError, match="未送出"):
            client.command("operator")
        assert blocked.is_set()
    finally:
        release.set()
    assert closed.wait(2)
    tls.wrap_socket.assert_not_called()


def test_operator_tls_uses_remaining_budget_and_never_sends_after_expiry(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    tls = MagicMock()
    monkeypatch.setattr(client, "identity_context", lambda: tls)
    clock = [0.0]
    monkeypatch.setattr(client.time, "monotonic", lambda: clock[0])
    raw = MagicMock()

    def dial(*args, **kwargs):
        clock[0] = 299.0
        return raw

    def handshake(sock, **kwargs):
        clock[0] = 300.0
        return conn

    conn = MagicMock()
    monkeypatch.setattr(client.socket, "create_connection", dial)
    tls.wrap_socket.side_effect = handshake
    with pytest.raises(client.ToolError, match="未送出"):
        client.command("operator")
    raw.settimeout.assert_called_once_with(1.0)
    conn.__enter__.return_value.sendall.assert_not_called()
    conn.__exit__.assert_called_once()


@pytest.mark.parametrize("action", ["operator-check", "pause", "status", "tap"])
def test_endpoint_loss_only_waits_for_operator(monkeypatch, action):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    monkeypatch.setattr(client, "identity_context", MagicMock())
    connect = Mock(side_effect=socket.gaierror(socket.EAI_NONAME, "private"))
    monkeypatch.setattr(client.socket, "create_connection", connect)
    with pytest.raises(client.ToolError, match="DNS") as err:
        client.command(action)
    assert "private" not in str(err.value)
    connect.assert_called_once()


def test_operator_does_not_retry_tls_or_lost_reply(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    tls = MagicMock()
    monkeypatch.setattr(client, "identity_context", lambda: tls)
    connect = MagicMock()
    monkeypatch.setattr(client.socket, "create_connection", connect)
    tls.wrap_socket.side_effect = ssl.SSLCertVerificationError()
    with pytest.raises(client.ToolError, match="SSLCertVerificationError"):
        client.command("operator")
    connect.assert_called_once()
    connect.reset_mock()
    tls.wrap_socket.side_effect = None
    conn = tls.wrap_socket.return_value.__enter__.return_value
    conn.makefile.return_value.__enter__.return_value.readline.side_effect = (
        TimeoutError()
    )
    with pytest.raises(client.ToolError, match="TimeoutError"):
        client.command("operator")
    connect.assert_called_once()
    conn.sendall.assert_called_once()


def test_client_budget_covers_package_queries_and_launch(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    context = MagicMock()
    monkeypatch.setattr(client.ssl, "create_default_context", lambda: context)
    monkeypatch.setattr(client.socket, "create_connection", MagicMock())
    conn = context.wrap_socket.return_value.__enter__.return_value
    reader = conn.makefile.return_value.__enter__.return_value
    reader.readline.return_value = b'{"result":{"yuu":true}}\n'
    assert client.command("yuu") == {"yuu": True}
    assert client.command("status") == {"yuu": True}
    assert client.command("health") == {"yuu": True}
    reader.readline.return_value = b'{"result":{"private":true}}\n'
    assert client.command("pause") == {"private": True}
    assert conn.settimeout.call_args_list == [call(100), call(100), call(100), call(70)]


def test_direct_install_client_only_polls_an_uncommitted_download(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    send = AsyncMock(side_effect=[{"downloading": True}, {"yuu": True}])
    monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(client, "apk_request", send)
    assert asyncio.run(client.install_yuu_apk()) == {"yuu": True}
    assert send.await_args_list == [call(), call()]
    send.reset_mock()
    send.side_effect = [client.ToolError("lost response")]
    with pytest.raises(client.ToolError, match="lost response"):
        asyncio.run(client.install_yuu_apk())
    send.assert_awaited_once_with()


def test_pending_apk_only_checks_status_after_a_slow_commit(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    send = AsyncMock(
        side_effect=[
            {"pending": True},
            client.StatusUnavailable("not ready"),
            {"pending": True},
            {"yuu": False},
            {"yuu": True},
        ]
    )
    monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(client, "apk_request", send)
    assert asyncio.run(client.install_yuu_apk()) == {"yuu": True}
    assert send.await_args_list == [call()] + [call(check_only=True)] * 4
    send.reset_mock()
    send.side_effect = [{"pending": True}, client.ToolError("Private mode")]
    with pytest.raises(client.ToolError, match="Private mode"):
        asyncio.run(client.install_yuu_apk())
    assert send.await_args_list == [call(), call(check_only=True)]


def test_slow_package_check_handles_only_transient_read_failures(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    connect = AsyncMock(side_effect=socket.gaierror())
    monkeypatch.setattr(client, "identity_context", Mock())
    monkeypatch.setattr(client.asyncio, "open_connection", connect)
    with pytest.raises(client.StatusUnavailable):
        asyncio.run(client.apk_request(check_only=True))
    with pytest.raises(client.ToolError) as err:
        asyncio.run(client.apk_request())
    assert not isinstance(err.value, client.StatusUnavailable)
    connect.side_effect = ssl.SSLCertVerificationError()
    with pytest.raises(client.ToolError) as err:
        asyncio.run(client.apk_request(check_only=True))
    assert not isinstance(err.value, client.StatusUnavailable)
    assert connect.await_count == 3


@pytest.mark.parametrize("eof", [b"", b'{"result":{"yuu":tr'])
def test_short_read_only_checks_retry_without_ever_replaying_install(monkeypatch, eof):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    read = AsyncMock(
        side_effect=[
            b'{"result":{"pending":true}}\n',
            eof,
            b'{"result":{"yuu":true}}\n',
            eof,
        ]
    )
    writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
    connect = AsyncMock(return_value=(Mock(readline=read), writer))
    monkeypatch.setattr(client, "identity_context", Mock())
    monkeypatch.setattr(client.asyncio, "open_connection", connect)
    monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
    assert asyncio.run(client.install_yuu_apk()) == {"yuu": True}
    assert writer.write.call_args_list == [
        call(b'["yuu-apk"]\n'),
        call(b'["yuu-status"]\n'),
        call(b'["yuu-status"]\n'),
    ]
    with pytest.raises(client.ToolError, match="Incomplete Android response"):
        asyncio.run(client.install_yuu_apk())
    assert connect.await_count == 4
    assert writer.wait_closed.await_count == 4


def test_reset_after_complete_reply_preserves_confirmation(monkeypatch, capsys):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    read = AsyncMock(
        side_effect=[
            b'{"result":{"pending":true}}\n',
            b'{"result":{"yuu":true}}\n',
        ]
    )
    writer = Mock(
        drain=AsyncMock(),
        wait_closed=AsyncMock(side_effect=ConnectionResetError("untrusted detail")),
    )
    monkeypatch.setattr(client, "identity_context", Mock())
    monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        client.asyncio,
        "open_connection",
        AsyncMock(return_value=(Mock(readline=read), writer)),
    )
    assert asyncio.run(client.install_yuu_apk()) == {"yuu": True}
    assert writer.write.call_args_list == [
        call(b'["yuu-apk"]\n'),
        call(b'["yuu-status"]\n'),
    ]
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.count("TLS shutdown") == 2
    assert "untrusted detail" not in output.err


@pytest.mark.parametrize("stop", ["cancel", "expiry", "private"])
def test_tls_reset_preserves_confirmation_stop_reason(monkeypatch, stop):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    async def check():
        started = asyncio.Event()
        original = asyncio.timeout
        deadline = original(None)

        async def read():
            assert not started.is_set(), "A stopped status check must not repeat"
            started.set()
            if stop == "private":
                return b'{"error":"Private mode"}\n'
            await asyncio.Future()

        writer = Mock(
            drain=AsyncMock(), wait_closed=AsyncMock(side_effect=ConnectionResetError)
        )
        monkeypatch.setattr(client, "identity_context", Mock())
        monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
        monkeypatch.setattr(
            client.asyncio,
            "timeout",
            lambda seconds: deadline if seconds == 300 else original(seconds),
        )
        monkeypatch.setattr(
            client.asyncio,
            "open_connection",
            AsyncMock(return_value=(Mock(readline=read), writer)),
        )
        async with original(3):
            task = asyncio.create_task(client.confirm_installation())
            await started.wait()
            if stop == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif stop == "expiry":
                deadline.reschedule(asyncio.get_running_loop().time())
                with pytest.raises(client.ToolError, match="unconfirmed"):
                    await task
            else:
                with pytest.raises(client.ToolError, match="Private mode"):
                    await task
        writer.write.assert_called_once_with(b'["yuu-status"]\n')
        writer.wait_closed.assert_awaited_once()

    asyncio.run(check())


def test_package_confirmation_expires_without_a_second_install(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    original = asyncio.timeout
    timeout = Mock(side_effect=lambda seconds: original(0))
    send = AsyncMock(return_value={"pending": True})
    monkeypatch.setattr(client, "apk_request", send)
    monkeypatch.setattr(client.asyncio, "timeout", timeout)
    with pytest.raises(client.ToolError, match="unconfirmed"):
        asyncio.run(client.install_yuu_apk())
    timeout.assert_called_once_with(300)
    send.assert_awaited_once_with()


def test_cancelled_mcp_download_never_submits_the_commit(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    send = AsyncMock(return_value={"downloading": True})
    monkeypatch.setattr(client, "apk_request", send)

    async def cancel_before_commit():
        waiting = asyncio.Event()

        async def hold_poll(seconds: int):
            assert seconds == 2
            waiting.set()
            await asyncio.Future()

        monkeypatch.setattr(client.asyncio, "sleep", hold_poll)
        task = asyncio.create_task(client.install_yuu_apk())
        await asyncio.wait_for(waiting.wait(), timeout=3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_before_commit())
    send.assert_awaited_once_with()


def test_mcp_cancel_during_tls_cannot_write_after_handshake(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
    import android_mcp as client

    writer = Mock(drain=AsyncMock(), wait_closed=AsyncMock())
    context = Mock()
    monkeypatch.setattr(client, "identity_context", lambda: context)

    async def cancel_in_handshake():
        connecting = asyncio.Event()
        complete = asyncio.Event()

        async def open_tls(*endpoint, **options):
            assert endpoint == client.SERVICE
            assert options["ssl"] is context
            assert options["server_hostname"] == client.SERVER_NAME
            connecting.set()
            await complete.wait()
            return Mock(
                readline=AsyncMock(return_value=b'{"result":{"yuu":true}}\n')
            ), writer

        monkeypatch.setattr(client.asyncio, "open_connection", open_tls)
        task = asyncio.create_task(client.install_yuu_apk())
        await asyncio.wait_for(connecting.wait(), timeout=3)
        task.cancel()
        complete.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        writer.write.assert_not_called()
        assert await client.install_yuu_apk() == {"yuu": True}
        writer.write.assert_called_once_with(b'["yuu-apk"]\n')
        writer.wait_closed.assert_awaited_once()

    asyncio.run(cancel_in_handshake())


@pytest.mark.parametrize(
    "failure",
    [
        "redirect",
        "length",
        "short",
        "digest",
        "changed",
        "timeout",
        "pm_offline",
        "pm_absent",
        "pm_timeout",
        None,
    ],
)
def test_pinned_split_install(control, monkeypatch, tmp_path, failure):
    package = control.yuu_apk
    expected = [b"base", b"abi", b"density"]
    assert len(package.PARTS) == len(expected)
    pins = [
        (suffix, len(data), hashlib.sha256(data).hexdigest())
        for data, (suffix, _, _) in zip(expected, package.PARTS)
    ]
    monkeypatch.setattr(package, "PARTS", pins)
    connections: list[Mock] = []

    def https(host, timeout, context):
        assert host == "pool.apk.aptoide.com" and timeout <= 20
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        conn = Mock()
        reply = conn.getresponse.return_value
        index = len(connections)
        body = expected[index]
        reply.status = 200
        reply.getheader.return_value = str(len(body))
        if index == 2:
            if failure == "redirect":
                reply.status = 302
            if failure == "length":
                reply.getheader.return_value = str(len(body) + 1)
            if failure == "short":
                body = body[:-1]
            if failure == "digest":
                body = bytes(len(body))
        reply.read1 = io.BytesIO(body).read1
        connections.append(conn)
        return conn

    monkeypatch.setattr(package.http.client, "HTTPSConnection", https)
    adb = Mock(
        side_effect=[
            b"",
            b"x86_64,arm64-v8a\n",
            b"",
            b"Success\n",
            b"package:com.yuurewards.app\n",
        ]
    )
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["yuu-apk"]) == {"downloading": True}
    task = control.download
    task.worker.join(timeout=3)
    assert not task.worker.is_alive()
    assert len(connections) == 3
    for conn, (suffix, _, _) in zip(connections, pins):
        assert conn.request.call_args.args == ("GET", package.PREFIX + suffix)
        conn.close.assert_called_once_with()
    assert not any(c.args[0] == "install-multiple" for c in adb.call_args_list)
    # A pause before commit must still take precedence over a completed download.
    control.private_mode("pause")
    with pytest.raises(control.Refused, match="Private mode"):
        control.dispatch(["yuu-apk"])
    control.private_mode("resume")
    if failure == "changed":
        task.files[0].write_bytes(b"evil")
    if failure in ("timeout", "pm_offline", "pm_absent", "pm_timeout"):
        adb.side_effect = {
            "timeout": [b"", subprocess.TimeoutExpired("install-multiple", 45)],
            "pm_offline": [b"", b"Success\n", control.Refused("offline")],
            "pm_absent": [b"", b"Success\n", b""],
            "pm_timeout": [b"", b"Success\n", subprocess.TimeoutExpired("pm", 20)],
        }[failure]
        assert control.dispatch(["yuu-apk"]) == {"pending": True}
        assert control.download is None
        # A concurrent download poll has no memory of the first caller's
        # timeout. The guard is shared by the bridge and operator process.
        assert (control.STATE / "yuu-installing").is_file()
        adb.side_effect = [b""]
        assert control.dispatch(["yuu-apk"]) == {"pending": True}
        assert control.download is None
        adb.side_effect = [
            subprocess.TimeoutExpired("pm", 20),
            b"",
            b"package:com.yuurewards.app\n",
        ]
        assert control.dispatch(["yuu-status"]) == {"pending": True}
        assert control.dispatch(["yuu-status"]) == {"yuu": False}
        assert control.dispatch(["yuu-status"]) == {"yuu": True}
        adb.side_effect = [b"package:com.yuurewards.app\n"]
        assert control.dispatch(["yuu-apk"]) == {"yuu": True}
        assert sum(c.args[0] == "install-multiple" for c in adb.call_args_list) == 1
    elif failure:
        with pytest.raises(control.Refused, match="verify"):
            control.dispatch(["yuu-apk"])
        assert not any(c.args[0] == "install-multiple" for c in adb.call_args_list)
    else:
        assert control.dispatch(["yuu-apk"]) == {"yuu": True}
        assert not (control.STATE / "yuu-installing").exists()
        assert adb.call_args_list[-2].args == (
            "install-multiple",
            "-R",
            *map(str, task.files),
        )
    assert not list(tmp_path.glob("yuu-*"))


def test_install_guard_survives_a_restart_and_expires(control, monkeypatch):
    guard = control.STATE / "yuu-installing"
    guard.touch()
    start = guard.stat().st_mtime
    clock = Mock(return_value=start + 419)
    monkeypatch.setattr(control, "time", Mock(time=clock))
    adb = Mock(side_effect=[b"", b"", b"x86_64,arm64-v8a\n"])
    monkeypatch.setattr(control, "adb", adb)
    fetch = Mock()
    monkeypatch.setattr(control.yuu_apk, "Download", fetch)
    assert control.dispatch(["yuu-apk"]) == {"pending": True}
    fetch.assert_not_called()
    clock.return_value = start + 420
    assert control.dispatch(["yuu-apk"]) == {"downloading": True}
    fetch.assert_called_once_with()
    assert all(c.args[0] != "install-multiple" for c in adb.call_args_list)


def test_restart_removes_only_stale_download_directories(control, tmp_path):
    staging = tmp_path / "packages"
    staging.mkdir()
    control.yuu_apk.STAGING = staging
    leftover = staging / "yuu-stale"
    leftover.mkdir()
    (leftover / "0.apk").write_bytes(b"partial")
    (staging / "other").mkdir()
    (staging / "yuu-link").symlink_to(tmp_path / "web")
    control.yuu_apk.clean_staging()
    assert not leftover.exists()
    assert (staging / "other").is_dir()
    assert (staging / "yuu-link").is_symlink() and (tmp_path / "web").is_dir()


def test_apk_install_skips_existing_and_rejects_incompatible_device(
    control, monkeypatch
):
    adb = Mock(side_effect=[b"package:com.yuurewards.app\n", b"", b"x86_64,x86\n"])
    monkeypatch.setattr(control, "adb", adb)
    assert control.dispatch(["yuu-apk"]) == {"yuu": True}
    with pytest.raises(control.Refused, match="ARM64"):
        control.dispatch(["yuu-apk"])
    assert control.download is None
    assert adb.call_count == 3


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
            if importlib.util.find_spec("mcp"):
                monkeypatch.syspath_prepend(str(WORKLOADS.parent / "scripts"))
                import android_mcp as client

                monkeypatch.setattr(client, "SERVICE", server.server_address)
                monkeypatch.setattr(client, "SERVER_NAME", "tls")
                monkeypatch.setattr(client, "IDENTITY", tmp_path)
                monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "tls.crt"))
                dispatch.reset_mock()
                dispatch.return_value = {"yuu": True}
                assert asyncio.run(client.install_yuu_apk()) == {"yuu": True}
                dispatch.assert_called_once_with(["yuu-apk"])
                dispatch.reset_mock()
                assert asyncio.run(client.apk_request(check_only=True)) == {"yuu": True}
                dispatch.assert_called_once_with(["yuu-status"])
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
