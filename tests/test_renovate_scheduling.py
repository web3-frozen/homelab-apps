"""The full Renovate image must stay off K3s servers, including etcd-only nodes."""

from pathlib import Path

import yaml


def test_renovate_excludes_control_plane_and_etcd():
    path = Path(__file__).resolve().parents[1] / "apps" / "renovate.yaml"
    (app,) = (
        obj
        for obj in yaml.safe_load_all(path.read_text())
        if obj
        and obj["kind"] == "Application"
        and obj["metadata"]["name"] == "renovate"
    )
    values = app["spec"]["source"]["helm"]["valuesObject"]
    affinity = values["affinity"]["nodeAffinity"]
    terms = affinity["requiredDuringSchedulingIgnoredDuringExecution"][
        "nodeSelectorTerms"
    ]
    assert terms
    for term in terms:
        for role in ("control-plane", "etcd"):
            assert {
                "key": f"node-role.kubernetes.io/{role}",
                "operator": "DoesNotExist",
            } in term["matchExpressions"]
