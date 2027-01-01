"""Only the JLP continuity alarm uses this route. Never send live metric labels."""

import shutil
import subprocess
from pathlib import Path

import pytest
import validate_gitops
import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_journal_route_is_limited_to_the_critical_jlp_alert():
    if not shutil.which("kubectl"):
        pytest.skip("Offline kubectl kustomize binary is not installed")
    raw = subprocess.check_output(
        ["kubectl", "kustomize", str(ROOT / "platform" / "monitoring")], text=True
    )
    configs = {
        doc["metadata"]["name"]: doc["spec"]
        for doc in yaml.load_all(raw, Loader=validate_gitops.KubernetesLoader)
        if doc
        and doc["kind"] == "AlertmanagerConfig"
        and doc["metadata"]["namespace"] == "monitoring"
    }
    spec = configs["jlp-journal-continuity-telegram"]
    route = spec["route"]
    assert route["matchers"] == [
        {"name": "namespace", "value": "jlp-hedge-bot", "matchType": "="},
        {"name": "alertname", "value": "JlpJournalRegression", "matchType": "="},
        {"name": "severity", "value": "critical", "matchType": "="},
    ]
    assert not route.get("routes")
    (receiver,) = spec["receivers"]
    assert receiver["name"] == route["receiver"]
    (target,) = receiver["telegramConfigs"]
    existing = configs["onchain-monitor-telegram"]["receivers"][0]["telegramConfigs"][0]
    # Compare as booleans to avoid printing recipient details on mismatch.
    same_destination = all(
        target.get(k) and target[k] == existing[k] for k in ("chatID", "botToken")
    )
    assert same_destination
    assert target["sendResolved"] is True
    assert target["message"].count("{{") == 1
    assert "{{ .Status | toUpper }}" in target["message"]

    rules = ROOT / "workloads" / "jlp-hedge-bot" / "prometheusrules.yaml"
    groups = yaml.safe_load(rules.read_text())["spec"]["groups"]
    (alert,) = (
        rule
        for group in groups
        for rule in group["rules"]
        if rule.get("alert") == "JlpJournalRegression"
    )
    assert alert["labels"]["severity"] == "critical"
