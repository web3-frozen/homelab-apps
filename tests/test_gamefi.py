"""Deployment safety invariants for the operator-only GameFi dashboard."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import validate_gitops
import yaml

WORKLOADS = Path(__file__).resolve().parents[1] / "workloads"
ROOT = WORKLOADS / "gamefi"


def docs(name):
    return {d["kind"]: d["spec"] for d in yaml.safe_load_all((ROOT / name).read_text())}


def test_only_the_existing_operator_can_reach_gamefi():
    ingress = (ROOT / "ingress.yaml").read_text()
    reference = (WORKLOADS / "mermaid" / "ingress.yaml").read_text()
    if ingress != reference.replace("mermaid", "gamefi"):
        raise AssertionError("Review change to the shared operator ingress contract")
    rules = docs("ingress.yaml")
    allow = rules["Middleware"]["ipAllowList"]
    ranges = allow["sourceRange"]
    assert len(ranges) == 1 and ranges[0].endswith("/32")
    assert allow["ipStrategy"] == {"depth": 1}
    route, = rules["IngressRoute"]["routes"]
    match = route["match"]
    assert "Host(`gamefi.example.com`)" in match and "||" not in match
    assert "Header(`X-Forwarded-Proto`, `https`)" in match
    if "Header(`CF-Connecting-IP`, `" + ranges[0][:-3] + "`)" not in match:
        raise AssertionError("Router does not require the exact Cloudflare IP")
    assert route["middlewares"] == [{"name": "gamefi-ip-allowlist"}]
    assert docs("service.yaml")["Service"]["type"] == "ClusterIP"
    policy = docs("network-policy.yaml")["NetworkPolicy"]
    rule, = policy["ingress"]
    peer, = rule["from"]
    assert peer["podSelector"]["matchLabels"] == {"app.kubernetes.io/name": "traefik"}
    assert peer["namespaceSelector"]["matchLabels"] == {"kubernetes.io/metadata.name": "kube-system"}
    assert rule["ports"] == [{"protocol": "TCP", "port": 8080}]
    assert set(policy["policyTypes"]) == {"Ingress", "Egress"}


def test_persistent_single_writer_and_locked_down_server():
    deployment = docs("deployment.yaml")["Deployment"]
    assert deployment["replicas"] == 1 and deployment["strategy"]["type"] == "Recreate"
    spec = deployment["template"]["spec"]
    assert spec["automountServiceAccountToken"] is False
    assert spec["securityContext"]["runAsNonRoot"] is True
    assert spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
    for container in spec["containers"] + spec["initContainers"]:
        security = container["securityContext"]
        assert security["allowPrivilegeEscalation"] is False
        assert security["readOnlyRootFilesystem"] is True
        assert security["capabilities"]["drop"] == ["ALL"]
    by_name = {c["name"]: c for c in spec["containers"]}
    for name in ("web", "collector"):
        mounts = {m["name"]: m for m in by_name[name]["volumeMounts"]}
        assert mounts["data"]["mountPath"] == "/data"
        assert mounts["data"].get("readOnly", False) == (name == "web")
    assert "collector" not in {m["name"] for m in by_name["web"]["volumeMounts"]}
    pvc = docs("storage.yaml")["PersistentVolumeClaim"]
    assert pvc["storageClassName"] == "longhorn" and pvc["accessModes"] == ["ReadWriteOnce"]


def test_rendered_environment_and_locked_playwright():
    if not shutil.which("kubectl"):
        pytest.skip("Offline kubectl kustomize binary is not installed")
    raw = subprocess.check_output(["kubectl", "kustomize", str(ROOT)], text=True)
    objects = list(yaml.safe_load_all(raw))
    validate_gitops.check_gamefi_browser(objects)
    kinds = {obj["kind"]: obj for obj in objects}
    spec = kinds["Deployment"]["spec"]["template"]["spec"]
    server = next(c for c in spec["containers"] if c["name"] == "web")
    env = {e["name"]: e["value"] for e in server["env"]}
    assert env["DASHBOARD_HOST"] == "gamefi.example.com"
    if [env["OPERATOR_CIDR"]] != kinds["Middleware"]["spec"]["ipAllowList"]["sourceRange"]:
        raise AssertionError("Server and middleware must require the same operator")
    configs = {obj["metadata"]["name"]: obj["data"] for obj in objects if obj["kind"] == "ConfigMap"}
    for volume in spec["volumes"]:
        if "configMap" in volume:
            data = configs[volume["configMap"]["name"]]
            assert all((ROOT / "app" / key).read_text() == content for key, content in data.items())
    for container in spec["containers"] + spec["initContainers"]:
        assert "@sha256:" in container["image"]


def test_reject_driver_only_bump_and_stale_lock(tmp_path, monkeypatch):
    app = tmp_path / "workloads" / "gamefi" / "app"
    app.mkdir(parents=True)
    monkeypatch.setattr(validate_gitops, "ROOT", tmp_path)
    dep = {"playwright-core": "1.66.1"}
    locked = {"": {"dependencies": dep}, "node_modules/playwright-core": {"version": "1.66.1"}}
    (app / "package.json").write_text(json.dumps({"dependencies": dep}))
    lock = app / "package-lock.json"
    lock.write_text(json.dumps({"packages": locked}))
    image = "mcr.microsoft.com/playwright:v1.66.0-noble@sha256:" + "a" * 64
    init = {"name": "browser-dependency", "image": image}
    collector = {"name": "collector", "image": image}
    pod = {"initContainers": [init], "containers": [collector]}
    obj = {
        "kind": "Deployment",
        "metadata": {"name": "gamefi", "namespace": "gamefi"},
        "spec": {"template": {"spec": pod}},
    }
    with pytest.raises(RuntimeError, match="Playwright image"):
        validate_gitops.check_gamefi_browser([obj])
    init["image"] = image.replace("1.66.0", "1.66.1")
    with pytest.raises(RuntimeError, match="Playwright image"):
        validate_gitops.check_gamefi_browser([obj])
    collector["image"] = init["image"]
    validate_gitops.check_gamefi_browser([obj])
    locked["node_modules/playwright-core"]["version"] = "1.66.0"
    lock.write_text(json.dumps({"packages": locked}))
    with pytest.raises(RuntimeError, match="locked"):
        validate_gitops.check_gamefi_browser([obj])
