"""Offline fixtures only. No ADB connection, identity material or live cluster."""

import base64
import hashlib
import json
import shutil
import stat
import subprocess
from pathlib import Path
from unittest.mock import Mock, call

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1] / "workloads/android"
DEVICE = "devices.homelab.local/seeker"


@pytest.fixture
def handset(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    import seeker

    monkeypatch.setattr(seeker, "HOME", tmp_path / "home")
    monkeypatch.setattr(seeker, "NODES", tmp_path / "nodes")
    monkeypatch.setattr(
        seeker, "invoke", Mock(side_effect=AssertionError("unexpected ADB"))
    )
    return seeker


def test_separate_stable_identity_and_public_display_only(handset, capsys):
    dummy = bytes(524)
    text = base64.b64encode(dummy)
    key = handset.HOME / ".android/adbkey"

    def fake(action, filename):
        path = Path(filename)
        assert path.name == "adbkey"
        if action == "keygen":
            assert path.parent != key.parent and not key.exists()
            path.write_bytes(b"fixture")
            path.with_suffix(".pub").write_bytes(text + b" old-comment")
            return b""
        assert action == "pubkey"
        return text + b" new-comment"

    handset.invoke.side_effect = fake
    for _ in range(2):
        assert (
            handset.identity()
            == hashlib.md5(dummy, usedforsecurity=False).digest().hex(":").upper()
        )
    assert sum(c.args[0] == "keygen" for c in handset.invoke.call_args_list) == 1
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(key.parent.stat().st_mode) == 0o700
    key.with_suffix(".pub").write_text("wrong")
    with pytest.raises(ValueError):
        handset.identity()
    key.unlink()
    with pytest.raises(FileNotFoundError):
        handset.identity()
    assert sum(c.args[0] == "keygen" for c in handset.invoke.call_args_list) == 1
    assert capsys.readouterr() == ("", "")


def test_no_symlink_or_device_fallback(handset, tmp_path):
    handset.HOME.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        handset.identity()
    with pytest.raises(ValueError):
        handset.main("serve")
    node = handset.NODES / "001/002"
    node.parent.mkdir(parents=True)
    node.touch()
    with pytest.raises(ValueError):
        handset.check_usb()
    handset.invoke.assert_not_called()


def test_product_model_and_adb_interface_all_required(handset, tmp_path):
    for name, value in (
        ("idVendor", "0e8d"),
        ("idProduct", "201d"),
        ("product", "Seeker"),
    ):
        (tmp_path / name).write_text(value + "\n")
    (tmp_path / "serial").mkdir()
    with pytest.raises(ValueError):
        handset.check_descriptors(tmp_path)
    for index, values in enumerate(
        (("ff", "42", "01"), ("06", "01", "01"), ("03", "01", "01"))
    ):
        path = tmp_path / f"1-1:1.{index}"
        path.mkdir()
        for attr, value in zip(
            ("bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol"),
            values,
            strict=True,
        ):
            (path / attr).write_text(value)
        if index < 2:
            handset.check_descriptors(tmp_path)
            (tmp_path / "idProduct").write_text("2008")
            with pytest.raises(ValueError):
                handset.check_descriptors(tmp_path)
            (tmp_path / "idProduct").write_text("201d")
        else:
            with pytest.raises(ValueError):
                handset.check_descriptors(tmp_path)


@pytest.mark.parametrize(
    "replies,ok",
    [
        ([b"device", b"Seeker", b"1"], True),
        ([b"unauthorized"], False),
        ([b"device", b"other"], False),
        ([b"device", b"Seeker", b"0"], False),
    ],
)
def test_readiness_only_uses_dedicated_local_transport(
    handset, monkeypatch, replies, ok
):
    monkeypatch.setattr(handset, "check_usb", Mock())
    handset.invoke.side_effect = replies
    if ok:
        handset.ready()
    else:
        with pytest.raises(ValueError):
            handset.ready()
    args = ("-H", "127.0.0.1", "-P", "5037", "-d")
    assert (
        handset.invoke.call_args_list
        == [
            call(*args, "get-state"),
            call(*args, "shell", "getprop", "ro.product.model"),
            call(*args, "shell", "getprop", "sys.boot_completed"),
        ][: len(replies)]
    )
    assert handset.SOCKET == "tcp:localhost:5037"
    assert handset.environment()["ADB_MDNS_AUTO_CONNECT"] == "0"
    assert "ADB_VENDOR_KEYS" not in handset.environment()


def test_raw_gitops_validation_only_sees_the_complete_android_deployment(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(str(ROOT.parents[1] / "scripts"))
    import validate_gitops

    monkeypatch.setattr(validate_gitops, "MANIFEST_ROOTS", ("workloads/android",))
    raw = validate_gitops.write_raw_manifests(tmp_path, [])
    deployments = [
        obj
        for obj in raw
        if validate_gitops.object_key(obj) == ("Deployment", "android", "android")
    ]
    assert len(deployments) == 1
    assert '"$patch":' not in json.dumps(raw)


def test_usb_allocation_and_pairing_are_isolated():
    if not shutil.which("kubectl"):
        pytest.skip("Install kubectl to render Kustomize")
    raw = subprocess.check_output(["kubectl", "kustomize", str(ROOT)], text=True)
    rendered = list(yaml.safe_load_all(raw))
    for obj in rendered:
        if obj["kind"] == "Deployment":
            # Kyverno require-labels checks the Deployment itself.
            assert (
                obj["metadata"]["labels"]["app"]
                == obj["spec"]["selector"]["matchLabels"]["app"]
            )
    objects = {
        (o["kind"], o["metadata"]["name"]): o["spec"] for o in rendered if "spec" in o
    }
    policy = objects["ValidatingAdmissionPolicy", "reserve-android-seeker"]
    assert policy["failurePolicy"] == "Fail"
    assert policy["validations"][0]["expression"].startswith(
        "!variables.initUsesPhone && ("
    )
    resources = {v["name"]: v["expression"] for v in policy["variables"]}
    for name in ("usesPhone", "initUsesPhone"):
        assert all(term in resources[name] for term in (DEVICE, "requests", "limits"))
    assert "initContainers" in resources["initUsesPhone"]
    expr = policy["validations"][0]["expression"] + " ".join(
        v["expression"] for v in policy["variables"]
    )
    assert all(
        v in expr
        for v in (
            DEVICE,
            "initContainers",
            "requests",
            "limits",
            "request.namespace == 'android'",
            "containers[0].name == 'usb'",
            "system:serviceaccount:kube-system:replicaset-controller",
            "android-seeker-home",
            "variables.usesPhone && variables.hasIdentity",
            "k3s-worker-5",
        )
    )
    assert objects["ValidatingAdmissionPolicyBinding", "reserve-android-seeker"] == {
        "policyName": "reserve-android-seeker",
        "validationActions": ["Deny"],
    }
    for name in ("android-seeker-sessions", "android-seeker-workloads"):
        assert objects["ValidatingAdmissionPolicyBinding", name] == {
            "policyName": name,
            "validationActions": ["Deny"],
        }
        assert objects["ValidatingAdmissionPolicy", name]["failurePolicy"] == "Fail"
    sessions = objects["ValidatingAdmissionPolicy", "android-seeker-sessions"]
    [connect] = sessions["matchConstraints"]["resourceRules"]
    assert set(connect["operations"]) == {"CONNECT", "UPDATE"}
    assert set(connect["resources"]) == {
        "pods/exec",
        "pods/attach",
        "pods/portforward",
        "pods/proxy",
        "pods/ephemeralcontainers",
    }
    sessions_guard = sessions["validations"][0]["expression"]
    assert "request.namespace != 'android'" in sessions_guard
    assert "!request.name.startsWith('android-seeker-')" in sessions_guard
    assert "!request.name.matches('^android-[a-z0-9]+-[a-z0-9]+$')" in sessions_guard
    assert all(
        value in expr
        for value in (
            "!variables.otherClaim",
            "variables.hasSession",
            "android-seeker-state",
            "['usb','control','viewer']",
        )
    )
    assert "c.name != 'usb'" in resources["otherClaim"]
    workloads = objects["ValidatingAdmissionPolicy", "android-seeker-workloads"]
    for claim in ("android-seeker-home", "android-seeker-state"):
        assert claim in workloads["matchConditions"][0]["expression"]
    assert all(
        value in workloads["validations"][0]["expression"]
        for value in (
            "system:serviceaccount:argocd:argocd-application-controller",
            "system:serviceaccount:kube-system:deployment-controller",
            "android-seeker-pair",
        )
    )
    plugin = objects["DaemonSet", "android-seeker-usb"]["template"]["spec"]
    assert [v["hostPath"]["path"] for v in plugin["volumes"]] == [
        "/var/lib/kubelet/device-plugins"
    ]
    assert json.loads(plugin["containers"][0]["args"][-1]) == {
        "name": "seeker",
        "groups": [{"count": 1, "usb": [{"vendor": "0e8d", "product": "201d"}]}],
    }
    deployment = objects["Deployment", "android-seeker-pair"]
    assert deployment["replicas"] == 0
    pair = next(
        o
        for o in rendered
        if o["kind"] == "Deployment" and o["metadata"]["name"] == "android-seeker-pair"
    )
    assert pair["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"] == "-1"
    assert deployment["strategy"]["type"] == "Recreate"
    pod = deployment["template"]["spec"]
    for spec in (plugin, pod):
        assert not spec["automountServiceAccountToken"]
        assert not any(
            spec.get(x)
            for x in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace")
        )
        assert spec["nodeSelector"]["kubernetes.io/hostname"] == "k3s-worker-5"
        for container in spec["containers"] + spec.get("initContainers", []):
            assert "@sha256:" in container["image"]
            assert not container.get("ports")
            security = container["securityContext"]
            assert security["readOnlyRootFilesystem"]
            assert (
                not security.get("privileged")
                and not security["allowPrivilegeEscalation"]
            )
            assert security["capabilities"] == {"drop": ["ALL"]}
    assert not any("hostPath" in v or "secret" in v for v in pod["volumes"])
    assert [
        v["persistentVolumeClaim"]["claimName"]
        for v in pod["volumes"]
        if "persistentVolumeClaim" in v
    ] == ["android-seeker-home"]
    [usb] = pod["containers"]
    assert usb["name"] == "usb"
    assert (
        usb["resources"]["limits"][DEVICE] == usb["resources"]["requests"][DEVICE] == 1
    )
    assert usb["readinessProbe"]["exec"]["command"][-1] == "ready"
    assert not any(
        spec.get("selector", {}).get("app") == "android-seeker-pair"
        for (kind, _), spec in objects.items()
        if kind == "Service"
    )
    assert objects["NetworkPolicy", "default-deny"] == {
        "podSelector": {},
        "policyTypes": ["Ingress", "Egress"],
    }


def test_keygen_interruption_does_not_publish_a_partial_identity(handset):
    def interrupted(action, path):
        assert action == "keygen"
        Path(path).write_bytes(b"fixture")
        raise subprocess.TimeoutExpired("synthetic", 5)

    handset.invoke.side_effect = interrupted
    with pytest.raises(subprocess.TimeoutExpired):
        handset.identity()
    assert not (handset.HOME / ".android").exists()
    assert not list(handset.HOME.iterdir())


def test_real_endpoint_reuses_trusted_usb_and_retains_emulator_data():
    if not shutil.which("kubectl"):
        pytest.skip("Install kubectl to render Kustomize")
    docs = list(
        yaml.safe_load_all(
            subprocess.check_output(["kubectl", "kustomize", str(ROOT)], text=True)
        )
    )
    deployments = {
        o["metadata"]["name"]: o["spec"] for o in docs if o["kind"] == "Deployment"
    }
    assert {k: d["replicas"] for k, d in deployments.items()} == {
        "android": 1,
        "android-seeker-pair": 0,
    }
    active = deployments["android"]["template"]
    pod = active["spec"]
    pair = deployments["android-seeker-pair"]["template"]["spec"]
    assert active["metadata"]["labels"]["app"] == "android"
    assert pod["nodeSelector"] == pair["nodeSelector"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False
    assert not any(
        pod.get(key)
        for key in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace")
    )
    containers = {c["name"]: c for c in pod["containers"]}
    init = {c["name"]: c for c in pod["initContainers"]}
    assert set(containers) == {"usb", "control", "viewer"}
    assert set(init) == {"seeker-identity", "prepare-home"}
    assert containers["usb"] == pair["containers"][0]
    assert init["seeker-identity"] == pair["initContainers"][0]
    assert [
        c["name"]
        for c in pod["containers"] + pod["initContainers"]
        if DEVICE in c["resources"]["limits"] or DEVICE in c["resources"]["requests"]
    ] == ["usb"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["runAsUser"] == 1300
    assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
    volumes = {v["name"]: v for v in pod["volumes"]}
    assert not any("hostPath" in v for v in pod["volumes"])
    assert {
        n: v["persistentVolumeClaim"]["claimName"]
        for n, v in volumes.items()
        if "persistentVolumeClaim" in v
    } == {"data": "android-seeker-home", "session-state": "android-seeker-state"}
    assert init["prepare-home"]["command"] == [
        "/usr/bin/mkdir",
        "-p",
        "-m",
        "0700",
        "/data/control",
    ]
    assert init["prepare-home"]["volumeMounts"] == [
        {"name": "session-state", "mountPath": "/data"}
    ]
    for c in (containers["usb"], init["seeker-identity"]):
        assert c["securityContext"]["runAsNonRoot"] is False
        assert {v["name"] for v in c["volumeMounts"]} == {"data", "tmp", "code"}
        assert c["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    for name, port, cert in (("control", 8443, "tls"), ("viewer", 8444, "viewer-tls")):
        c = containers[name]
        assert [x.get("value") for x in c["env"] if x["name"] == "ANDROID_BACKEND"] == [
            "seeker"
        ]
        assert [p["containerPort"] for p in c["ports"]] == [port]
        assert "runAsUser" not in c["securityContext"]
        assert c["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        mounts = {v["name"]: v for v in c["volumeMounts"]}
        assert set(mounts) == {
            name,
            cert,
            "session-state",
            "handoff",
            name + "-tmp",
            name + "-packages",
        }
        assert mounts[cert]["readOnly"] and mounts[name]["readOnly"]
        assert mounts["session-state"]["mountPath"] == "/state"
        assert mounts["session-state"]["subPath"] == "control"
    assert all(
        o["spec"]["selector"] == {"app": "android"}
        for o in docs
        if o["kind"] == "Service"
    )
