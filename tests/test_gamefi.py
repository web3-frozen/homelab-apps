"""Deployment safety invariants for the GameFi dashboard."""

import shutil
import subprocess
from pathlib import Path

import yaml


WORKLOADS = Path(__file__).resolve().parents[1] / "workloads"
ROOT = WORKLOADS / "gamefi"


def docs(name):
    return {d["kind"]: d["spec"] for d in yaml.safe_load_all((ROOT / name).read_text())}


def test_existing_operator_gate_is_unchanged():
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
        import pytest
        pytest.skip("Offline kubectl kustomize binary is not installed")
    raw = subprocess.check_output(["kubectl", "kustomize", str(ROOT)], text=True)
    objects = list(yaml.safe_load_all(raw))
    kinds = {obj["kind"]: obj for obj in objects}
    spec = kinds["Deployment"]["spec"]["template"]["spec"]
    server = next(c for c in spec["containers"] if c["name"] == "web")
    env = {e["name"]: e["value"] for e in server["env"]}
    assert env["DASHBOARD_HOST"] == "gamefi.example.com"
    assert env["PUBLIC_TEST_UNTIL"] == "2026-12-26T14:00:00.000Z"
    ingresses = {
        obj["metadata"]["name"]: obj["spec"]
        for obj in objects if obj["kind"] == "IngressRoute"
    }
    assert set(ingresses) == {"gamefi", "gamefi-public-test"}
    assert ingresses["gamefi-public-test"]["entryPoints"] == ["web"]
    public, = ingresses["gamefi-public-test"]["routes"]
    original, = ingresses["gamefi"]["routes"]
    assert 0 < public["priority"] < original["priority"]
    assert public["services"] == [{"name": "gamefi", "port": 80}]
    assert public["match"] == (
        'Host(`gamefi.example.com`) && Header(`X-Forwarded-Proto`, `https`) && '
        'HeaderRegexp(`CF-Connecting-IP`, `^[0-9A-Fa-f:.]+$`) && '
        '(Method(`GET`) || Method(`HEAD`)) && '
        '(Path(`/`) || Path(`/style.css`) || Path(`/app.js`) || Path(`/api/market`))'
    )
    if [env["OPERATOR_CIDR"]] != kinds["Middleware"]["spec"]["ipAllowList"]["sourceRange"]:
        raise AssertionError("Server and middleware must require the same operator")
    configs = {obj["metadata"]["name"]: obj["data"] for obj in objects if obj["kind"] == "ConfigMap"}
    for volume in spec["volumes"]:
        if "configMap" in volume:
            data = configs[volume["configMap"]["name"]]
            assert all((ROOT / "app" / key).read_text() == content for key, content in data.items())
    for container in spec["containers"] + spec["initContainers"]:
        assert "@sha256:" in container["image"]
