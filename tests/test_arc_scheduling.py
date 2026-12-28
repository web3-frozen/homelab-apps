"""Dedicated etcd nodes keep a kubelet but lack the control-plane label."""

from pathlib import Path

import pytest
import yaml

APPS = Path(__file__).resolve().parents[1] / "apps"


@pytest.mark.parametrize(
    ("filename", "name"),
    [
        ("arc-homelab-apps-security.yaml", "homelab-security"),
        ("arc-homelab-apps-validate.yaml", "homelab-validate"),
        ("arc-scale-sets.yaml", "homelab-linux"),
    ],
)
def test_runner_pods_exclude_control_plane_and_etcd(filename, name):
    applications = yaml.safe_load_all((APPS / filename).read_text())
    configs = (
        app["spec"]["source"].get("helm", {}).get("valuesObject", {})
        for app in applications
        if app and app["kind"] == "Application"
    )
    (values,) = (
        config for config in configs if config.get("runnerScaleSetName") == name
    )
    affinity = values["template"]["spec"]["affinity"]["nodeAffinity"]
    terms = affinity["requiredDuringSchedulingIgnoredDuringExecution"][
        "nodeSelectorTerms"
    ]
    assert terms
    # Each term is an alternative, so every term needs both exclusions.
    for term in terms:
        for role in ("control-plane", "etcd"):
            assert {
                "key": f"node-role.kubernetes.io/{role}",
                "operator": "DoesNotExist",
            } in term["matchExpressions"]
