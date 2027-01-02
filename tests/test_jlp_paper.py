"""Safety properties for the JLP PAPER profile. Also checked on CI renders."""
from copy import deepcopy
from pathlib import Path

import yaml
import pytest
from check_jlp_paper import (
    check_auth, check_paper, check_route, live_approval, HOST, PLAN_B, RETIRED,
    FALLBACK, HISTORY, HISTORY_ENV, HISTORY_SPEC, PRIMARY, ALCHEMY, ALCHEMY_ENV, ALCHEMY_SPEC,
    ALCHEMY_SECOND, ALCHEMY_SECOND_ENV, ALCHEMY_SECOND_SPEC, SECOND, PAIR,
    TELEGRAM, TELEGRAM_SPEC, TELEGRAM_TOKEN_ENV, TELEGRAM_CHAT_ENV, TG_TOKEN, TG_CHAT,
    QUOTA, QUOTA_ENV, QUOTA_KEY, quota_manifest,
    SIGNER, SIGNER_FIELDS, SIGNER_MOUNT, SIGNER_PATH_FIELDS, SIGNER_SPEC, SIGNER_VOLUME, WATCH,
)


# Independent fixture for the activation runner. It signs at most one exact
# 10 USDC deposit. The generic execution ceilings are the parser minima.
ACTIVATION_LIMITS = {
    "MAX_DAILY_TRADES": "1", "MAX_SINGLE_TRADE_USD": "20",
    "MAX_DAILY_TURNOVER_USD": "100", "MAX_BORROW_APR_PCT": "18",
}

ROOT = Path(__file__).resolve().parents[1]
JLP = ROOT / "workloads/jlp-hedge-bot"
AUTH = ROOT / "platform/authentik"


def load(f):
    return yaml.safe_load(f.read_text())


def test_signer_only_for_an_explicit_pacifica_live_profile():
    resources = load(JLP / "kustomization.yaml")["resources"]
    assert "keystore-external-secret.yaml" not in resources
    cfg = dict(row.split("=", 1) for row in (JLP / "paper.env").read_text().splitlines()
               if row and not row.startswith("#"))
    plan_b = cfg.get("HEDGE_VENUE") == "pacifica"
    live = cfg["LIVE_ENABLED"] == "true"
    activation = plan_b and cfg.get("PACIFICA_ACTIVATION_ONLY") == "true"
    if not activation:
        assert "PACIFICA_ACTIVATION_ONLY" not in cfg
    assert ("pacifica-signer.yaml" in resources) is live
    dep = load(JLP / "deployment.yaml")
    pod = dep["spec"]["template"]["spec"]
    replicas = dep["spec"]["replicas"]
    image, = load(JLP / "kustomization.yaml")["images"]
    assert replicas in (0, 1)
    if image["digest"] == RETIRED:
        assert replicas == 0
    assert {v["name"] for v in pod["volumes"]} == {"state", "tmp"} | ({"solana-signer"} if live else set())
    bot, = pod["containers"]
    refs = {e["name"]: e["valueFrom"] for e in bot["env"]}
    history = plan_b and replicas == 1
    assert ("pacifica-history-rpc.yaml" in resources) is history
    assert ("pacifica-alchemy-rpc.yaml" in resources) is history
    assert ("pacifica-alchemy-rpc-second.yaml" in resources) is history
    assert ("pacifica-telegram.yaml" in resources) is history
    quota = "pacifica-proof-quota.yaml" in resources
    state = dep["metadata"].get("annotations", {}).get(HOST + "/proof-quota")
    assert (state is not None) is quota
    if quota:
        assert history and live and not activation and cfg["PACIFICA_ALLOW_OWNER_SIGNING"] == "true"
        if state == "prepare":
            assert QUOTA_KEY not in refs
        else:
            assert state.startswith("verified-sha256:")
            assert refs.pop(QUOTA_KEY) == {"secretKeyRef": {"name": QUOTA, "key": QUOTA_KEY}}
        source = load(JLP / "pacifica-proof-quota.yaml")
        source["metadata"]["namespace"] = load(JLP / "kustomization.yaml")["namespace"]
        assert source == quota_manifest()
    if history:
        assert cfg[PAIR] == "alchemy-helius"
        assert PRIMARY not in cfg and FALLBACK not in cfg
        assert refs.pop(PRIMARY) == {"secretKeyRef": {"name": ALCHEMY, "key": PRIMARY}}
        assert load(JLP / "pacifica-alchemy-rpc.yaml")["spec"] == ALCHEMY_SPEC
        assert refs.pop(SECOND) == {"secretKeyRef": {"name": ALCHEMY_SECOND, "key": SECOND, "optional": True}}
        assert load(JLP / "pacifica-alchemy-rpc-second.yaml")["spec"] == ALCHEMY_SECOND_SPEC
        assert refs.pop(FALLBACK) == {"secretKeyRef": {"name": HISTORY, "key": FALLBACK}}
        assert load(JLP / "pacifica-history-rpc.yaml")["spec"] == HISTORY_SPEC
        assert refs.pop(TG_TOKEN) == {"secretKeyRef": {"name": TELEGRAM, "key": TG_TOKEN}}
        assert refs.pop(TG_CHAT) == {"secretKeyRef": {"name": TELEGRAM, "key": TG_CHAT}}
        assert load(JLP / "pacifica-telegram.yaml")["spec"] == TELEGRAM_SPEC
    assert set(refs) == ({"SOLANA_WALLET_ADDRESS"} if plan_b else {"SOLANA_WALLET_ADDRESS", "HL_MASTER_ADDRESS"})
    for name in refs:
        assert refs[name]["secretKeyRef"] == {"name": "jlp-watch-addresses", "key": name}
    assert all("secretRef" not in source for source in bot["envFrom"])
    assert cfg["AUTO_OPEN"] == ("true" if plan_b and replicas and not activation else "false")
    assert cfg["AUTO_LOOP_REBALANCE"] == "false"
    if plan_b:
        assert cfg["PLAN_B_IMAGE_DIGEST"] == image["digest"]
        expected_plan = {**PLAN_B, **(ACTIVATION_LIMITS if activation else {})}
        assert all(cfg.get(key) == value for key, value in expected_plan.items()
                   if key != "PACIFICA_PREFUNDED_USDC")
        if activation:
            assert replicas == 1 and cfg["PACIFICA_PREFUNDED_USDC"] == "10"
        elif replicas:
            assert cfg["PACIFICA_PREFUNDED_USDC"] == "10"
        else:
            assert cfg["PACIFICA_PREFUNDED_USDC"] == "0"
    if live:
        assert plan_b and replicas == 1
        signer = {key: value for key, value in SIGNER_FIELDS.items()
                  if not (activation and key == "PACIFICA_ALLOW_OWNER_SIGNING")}
        assert all(cfg.get(key) == value for key, value in signer.items())
        assert {key for key in cfg if key in SIGNER_FIELDS} == set(signer)
        if activation:
            assert "PACIFICA_ALLOW_OWNER_SIGNING" not in cfg
        assert load(JLP / "pacifica-signer.yaml")["spec"] == SIGNER_SPEC
        assert pod["volumes"][-1] == SIGNER_VOLUME
        assert bot["volumeMounts"][-1] == SIGNER_MOUNT
    else:
        assert cfg["LIVE_ENABLED"] == "false"
        assert not any(key in SIGNER_FIELDS or key.endswith("_FILE") for key in cfg)
    assert cfg["ADMIN_CONTROL_ENABLED"] == ("true" if replicas else "false")
    assert cfg["ADMIN_OPERATOR_USERNAME"] == "akadmin"
    assert cfg["ADMIN_REQUIRE_AUTH"] == "true"
    assert cfg["BIND_HOST"] == "0.0.0.0"
    assert int(cfg["MAX_SINGLE_TRADE_USD"]) <= 10000
    assert int(cfg["MAX_DAILY_TURNOVER_USD"]) <= 20000
    assert float(cfg["WARN_HL_LEVERAGE"]) <= 2.7
    assert float(cfg["WARN_HL_LIQ_DIST_PCT"]) >= 32
    assert float(cfg["MAX_BORROW_APR_PCT"]) <= 18


def active_routes():
    routes = list(yaml.safe_load_all((JLP / "ingress.yaml").read_text()))
    callback = list(yaml.safe_load_all((AUTH / "jlp-auth-ingress.yaml").read_text()))
    # Installing the new target-branch policy precedes the first active render.
    # Only the dormant fixture needs an upgrade. Never rewrite an active input.
    dormant = not load(JLP / "deployment.yaml")["spec"]["replicas"]
    if dormant and routes[2]["spec"]["forwardAuth"]["trustForwardHeader"] is False:
        fields = routes[1]["spec"]["headers"]["customRequestHeaders"]
        for name in FORWARDED:
            fields[name] = ""
        fields.update(PINNED)
        auth = routes[2]["spec"]["forwardAuth"]
        auth["trustForwardHeader"] = True
        auth["authRequestHeaders"].append("X-Forwarded-Proto")
        callback.insert(1, {
            "apiVersion": "traefik.io/v1alpha1", "kind": "Middleware",
            "metadata": {"name": "jlp-auth-strip-forwarded", "namespace": "authentik"},
            "spec": {"headers": {"customRequestHeaders": fields.copy()}},
        })
        callback[-1]["spec"]["routes"][0]["middlewares"].append({"name": "jlp-auth-strip-forwarded"})
    return routes, callback


FORWARDED = [
    "Forwarded", "X-Forwarded-For", "X-Forwarded-Uri", "X-Forwarded-Method",
    "X-Forwarded-Prefix", "X-Forwarded-Server", "X-Forwarded-Scheme",
    "X-Forwarded-Tls-Client-Cert", "X-Forwarded-Tls-Client-Cert-Info",
    "X-Real-Ip", "X-Scheme", "X-Original-Url",
]
PINNED = {"X-Forwarded-Host": "jlp.dummysui.monster", "X-Forwarded-Proto": "https", "X-Forwarded-Port": "443"}


def test_unmounted_original_route_is_rejected_for_activation():
    routes, _ = active_routes()
    fields = routes[1]["spec"]["headers"]["customRequestHeaders"]
    for key in [*FORWARDED, *PINNED]:
        del fields[key]
    auth = routes[2]["spec"]["forwardAuth"]
    auth["trustForwardHeader"] = False
    auth["authRequestHeaders"].remove("X-Forwarded-Proto")
    check_route(routes, dormant=True)
    with pytest.raises(ValueError):
        check_route(routes)
    del fields["Authorization"]
    with pytest.raises(ValueError):
        check_route(routes, dormant=True)


@pytest.mark.parametrize("callback", [False, True])
@pytest.mark.parametrize("header", [*FORWARDED, *PINNED, "Authorization", "X-authentik-username"])
def test_active_jlp_routes_sanitize_all_forwarded_identity(callback, header):
    routes, auth = active_routes()
    test = auth if callback else routes
    check_route(test, callback)
    clean = test[1]["spec"]["headers"]["customRequestHeaders"]
    del clean[header]
    with pytest.raises(ValueError):
        check_route(test, callback)


@pytest.mark.parametrize("field", ["trust", "identity", "host", "uri", "method", "protocol", "order", "disabled"])
def test_active_proxy_cannot_inherit_a_client_redirect_or_identity(field):
    routes, _ = active_routes()
    check_route(routes)
    auth = routes[2]["spec"]["forwardAuth"]
    if field == "protocol":
        routes[1]["spec"]["headers"]["customRequestHeaders"]["X-Forwarded-Proto"] = "http"
    elif field == "order":
        routes[-1]["spec"]["routes"][0]["middlewares"].reverse()
    elif field == "trust":
        auth["trustForwardHeader"] = 1
    elif field == "disabled":
        auth["trustForwardHeader"] = False
    else:
        auth["authRequestHeaders"].append("Authorization" if field == "identity" else "X-Forwarded-" + field.title())
    with pytest.raises(ValueError):
        check_route(routes)


def test_jlp_requires_explicit_private_route_and_role_bindings():
    active = bool(load(JLP / "deployment.yaml")["spec"]["replicas"])
    assert ("ingress.yaml" in load(JLP / "kustomization.yaml")["resources"]) is active
    assert ("jlp-auth-ingress.yaml" in load(AUTH / "kustomization.yaml")["resources"]) is active
    auth = load(AUTH / "authentik-blueprints.yaml")["data"]["homelab-sso.yaml"]
    assert "group: !KeyOf jlp-operators" in auth and "jlp-viewers" not in auth
    assert auth.count("target: !KeyOf jlp-application") == 1
    routes = list(yaml.safe_load_all((JLP / "ingress.yaml").read_text()))
    middlewares = {r["metadata"]["name"]: r["spec"] for r in routes if r["kind"] == "Middleware"}
    route, = [r for r in routes if r["kind"] == "IngressRoute"]
    assert [m["name"] for m in route["spec"]["routes"][0]["middlewares"]] == [
        "jlp-ip-allowlist", "jlp-strip-identity", "jlp-forward-auth",
    ]
    forwarded = middlewares["jlp-forward-auth"]["forwardAuth"]
    if active:
        assert forwarded["trustForwardHeader"] is True
        check_route(routes)
    identity = {"X-authentik-username", "X-authentik-groups", "X-authentik-meta-app"}
    assert set(forwarded["authResponseHeaders"]) == identity
    stripped = middlewares["jlp-strip-identity"]["headers"]["customRequestHeaders"]
    assert all(stripped.get(h) == "" for h in identity | {"Authorization"})


def test_metrics_cover_an_unready_pod_and_a_missing_first_poll():
    assert load(JLP / "service.yaml")["spec"]["publishNotReadyAddresses"] is True
    rules = load(JLP / "prometheusrules.yaml")["spec"]["groups"][0]["rules"]
    expr = {r["alert"]: r["expr"] for r in rules}
    assert 'jlp_bot_last_poll_timestamp_seconds{namespace="jlp-hedge-bot"} == 0' in expr["JlpHedgeBotPollStale"]
    assert "jlp_bot_notification_failures_total" in expr["JlpNotificationFailure"]
    assert "jlp_bot_pending" in expr["JlpPendingAction"]
    assert 'unless (jlp_bot_pacifica_exact_balance_wait{namespace="jlp-hedge-bot"} == 1)' in expr["JlpPendingAction"]
    assert expr["JlpPacificaExactBalanceWait"].strip() == 'jlp_bot_pacifica_exact_balance_wait{namespace="jlp-hedge-bot"} == 1'
    assert "jlp_bot_account_ok" in expr["JlpAccountUnavailable"]
    assert "kube_deployment_spec_replicas" in expr["JlpHedgeBotDown"]


@pytest.mark.parametrize("old,new", [
    ("group: !KeyOf jlp-operators", "group: !KeyOf jlp-viewers"),
    ("enabled: true", "enabled: false"),
    ("failure_result: false", "failure_result: true"),
    ("intercept_header_auth: false", "intercept_header_auth: true"),
    ("slug: jlp-hedge-bot", "slug: different-application"),
])
def test_sso_bindings_cannot_be_disabled_or_reassigned(old, new):
    config = load(AUTH / "authentik-blueprints.yaml")
    routes = list(yaml.safe_load_all((JLP / "ingress.yaml").read_text()))
    check_auth([config], routes)
    source = config["data"]["homelab-sso.yaml"]
    prefix, end = source.split("id: jlp-forward-provider", 1)
    assert old in end
    config["data"]["homelab-sso.yaml"] = prefix + "id: jlp-forward-provider" + end.replace(old, new, 1)
    with pytest.raises(ValueError):
        check_auth([config], routes)


def rendered_paper():
    # Keep the security assertions executable on machines without kubectl.
    profile = load(JLP / "kustomization.yaml")
    docs = [load(JLP / name) for name in profile["resources"] if name not in ("ingress.yaml", "pacifica-signer.yaml", "pacifica-history-rpc.yaml", "pacifica-alchemy-rpc.yaml", "pacifica-alchemy-rpc-second.yaml", "pacifica-telegram.yaml", "pacifica-proof-quota.yaml")]
    name = "jlp-hedge-bot-config-1234567890"
    values = dict(
        row.split("=", 1) for row in (JLP / "paper.env").read_text().splitlines()
        if row and not row.startswith("#")
    )
    docs.append({"kind": "ConfigMap", "metadata": {"name": name}, "data": values, "immutable": True})
    for row in docs:
        if row["kind"] != "Namespace":
            row["metadata"]["namespace"] = profile["namespace"]
    deployment = next(row for row in docs if row["kind"] == "Deployment")
    # The synthetic dormant profile above excludes the optional source.
    # Strip only its marker here. The on-disk fixture preserves the real metadata.
    metadata = deployment["metadata"]
    if HOST + "/proof-quota" in metadata.get("annotations", {}):
        del metadata["annotations"][HOST + "/proof-quota"]
        if not metadata["annotations"]:
            del metadata["annotations"]
    spec = deployment["spec"]
    pod = spec["template"]["spec"]
    spec["replicas"] = 0
    values["ADMIN_CONTROL_ENABLED"] = "false"
    values.update(AUTO_OPEN="false", LIVE_ENABLED="false")
    if values.get("HEDGE_VENUE") == "pacifica":
        values.pop(PAIR, None)
        values[PRIMARY] = "https://api.mainnet-beta.solana.com"
        values[FALLBACK] = "https://solana-rpc.publicnode.com"
        pod["containers"][0]["env"] = pod["containers"][0]["env"][:1]
        values["PLAN_B_IMAGE_DIGEST"] = RETIRED
        values["PACIFICA_PREFUNDED_USDC"] = "0"
        values.pop("PACIFICA_ACTIVATION_ONLY", None)
        # Reconstruct the dormant profile even when the checkout is rehearsing
        # activation. The on-disk profile is checked separately, without edits.
        for key in ("MAX_DAILY_TRADES", "MAX_SINGLE_TRADE_USD", "MAX_DAILY_TURNOVER_USD"):
            values[key] = PLAN_B[key]
        for key in SIGNER_FIELDS:
            values.pop(key, None)
        pod["containers"][0]["volumeMounts"] = pod["containers"][0]["volumeMounts"][:2]
        pod["volumes"] = pod["volumes"][:2]
    for c in pod["containers"] + pod["initContainers"]:
        c["image"] += "@" + RETIRED
    pod["containers"][0]["envFrom"][0]["configMapRef"]["name"] = name
    return docs, spec, pod, values


def rendered_disk_profile():
    profile = load(JLP / "kustomization.yaml")
    docs = []
    for name in profile["resources"]:
        docs.extend(yaml.safe_load_all((JLP / name).read_text()))
    name = "jlp-hedge-bot-config-1234567890"
    values = dict(
        row.split("=", 1) for row in (JLP / "paper.env").read_text().splitlines()
        if row and not row.startswith("#")
    )
    docs.append({"kind": "ConfigMap", "metadata": {"name": name}, "data": values, "immutable": True})
    for row in docs:
        if row["kind"] != "Namespace":
            row["metadata"]["namespace"] = profile["namespace"]
    dep = next(row for row in docs if row["kind"] == "Deployment")
    spec = dep["spec"]
    pod = spec["template"]["spec"]
    digest = profile["images"][0]["digest"]
    for c in pod["containers"] + pod["initContainers"]:
        c["image"] = c["image"].split("@", 1)[0] + "@" + digest
    pod["containers"][0]["envFrom"][0]["configMapRef"]["name"] = name
    return docs, spec, pod, values


def test_on_disk_manifest_is_accepted_with_its_exact_approvals():
    docs, spec, pod, config = rendered_disk_profile()
    if spec["replicas"]:
        annotations = spec["template"]["metadata"]["annotations"]
        release = (
            f'{pod["containers"][0]["image"]} '
            f'{annotations[HOST + "/revision"]} {annotations[HOST + "/build"]}'
        )
        if config["LIVE_ENABLED"] == "true":
            identity = approved_identity()
            receipt = live_approval(docs, release, identity)
            check_paper(docs, release, receipt, identity)
            with pytest.raises(ValueError):
                check_paper(docs, "", receipt, identity)
            with pytest.raises(ValueError, match="separate LIVE"):
                check_paper(docs, release, "", identity)
            with pytest.raises(ValueError, match="separate LIVE"):
                check_paper(docs, release, receipt + "x", identity)
        else:
            check_paper(docs, release)
            with pytest.raises(ValueError):
                check_paper(docs, "", "")
    else:
        check_paper(docs)


def with_history_rpc(docs, pod, config):
    del config[FALLBACK], config[PRIMARY]
    config[PAIR] = "alchemy-helius"
    pod["containers"][0]["env"].append(deepcopy(HISTORY_ENV))
    docs.append({
        "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
        "metadata": {"name": HISTORY, "namespace": "jlp-hedge-bot"},
        "spec": deepcopy(HISTORY_SPEC),
    })
    pod["containers"][0]["env"].append(deepcopy(ALCHEMY_ENV))
    docs.append({
        "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
        "metadata": {"name": ALCHEMY, "namespace": "jlp-hedge-bot"},
        "spec": deepcopy(ALCHEMY_SPEC),
    })
    pod["containers"][0]["env"].append(deepcopy(ALCHEMY_SECOND_ENV))
    docs.append({
        "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
        "metadata": {"name": ALCHEMY_SECOND, "namespace": "jlp-hedge-bot"},
        "spec": deepcopy(ALCHEMY_SECOND_SPEC),
    })
    pod["containers"][0]["env"].append(deepcopy(TELEGRAM_TOKEN_ENV))
    pod["containers"][0]["env"].append(deepcopy(TELEGRAM_CHAT_ENV))
    docs.append({
        "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
        "metadata": {"name": TELEGRAM, "namespace": "jlp-hedge-bot"},
        "spec": deepcopy(TELEGRAM_SPEC),
    })


def test_paper_gate_refuses_signing_material_and_old_runtime():
    docs, spec, pod, config = rendered_paper()
    check_paper(docs)
    spec["replicas"] = 1
    with pytest.raises(ValueError):
        check_paper(docs)
    for c in pod["containers"] + pod["initContainers"]:
        c["image"] = c["image"].replace(RETIRED, "sha256:" + "1" * 64)
    with pytest.raises(ValueError):
        check_paper(docs)
    revision = "a" * 40
    run = "123456/1"
    spec["template"]["metadata"]["annotations"].update({
        "jlp.dummysui.monster/revision": revision,
        "jlp.dummysui.monster/build": run,
    })
    image = pod["containers"][0]["image"]
    release = f"{image} {revision} {run}"
    for unapproved in ("", image, release + " ", release.replace("11111", "22222"),
                       release.replace(revision, "b" * 40), release.replace(run, "123456/2")):
        with pytest.raises(ValueError):
            check_paper(docs, unapproved)
    config["ADMIN_CONTROL_ENABLED"] = "true"
    if config.get("HEDGE_VENUE") == "pacifica":
        config.update(AUTO_OPEN="true", PLAN_B_IMAGE_DIGEST=image.split("@")[-1], PACIFICA_PREFUNDED_USDC="10")
        with_history_rpc(docs, pod, config)
    for r in active_routes()[0]:
        r["metadata"]["namespace"] = "jlp-hedge-bot"
        docs.append(r)
    check_paper(docs, release)
    config["HL_AGENT_KEY"] = "unused-fixture"
    with pytest.raises(ValueError):
        check_paper(docs, release)


def test_paper_gate_rejects_an_extra_container_or_unauthorized_network_access():
    docs, _, pod, _ = rendered_paper()
    check_paper(docs)
    with pytest.raises(ValueError):
        check_paper([*docs, {"kind": "Job"}])
    pod["automountServiceAccountToken"] = True
    with pytest.raises(ValueError):
        check_paper(docs)
    pod["automountServiceAccountToken"] = False
    pod["hostNetwork"] = True
    with pytest.raises(ValueError):
        check_paper(docs)
    del pod["hostNetwork"]
    network = next(row for row in docs if row["kind"] == "NetworkPolicy")["spec"]
    network["egress"] = [{}]
    with pytest.raises(ValueError):
        check_paper(docs)

@pytest.mark.parametrize("change", ["liveness", "readiness", "host", "path", "port", "timeout", "termination", "command", "http"])
def test_paper_gate_requires_effective_daemon_and_probes(change):
    docs, _, pod, config = rendered_paper()
    bot = pod["containers"][0]
    if change == "liveness":
        del bot["livenessProbe"]
    elif change == "readiness":
        del bot["readinessProbe"]
    elif change == "host":
        bot["livenessProbe"]["httpGet"]["host"] = "other.example"
    elif change == "path":
        bot["readinessProbe"]["httpGet"]["path"] = "/healthz"
    elif change == "port":
        bot["ports"][0]["containerPort"] = 8081
    elif change == "timeout":
        bot["readinessProbe"]["timeoutSeconds"] = 0
    elif change == "termination":
        pod["terminationGracePeriodSeconds"] = 1
    elif change == "command":
        bot["args"] = ["dist/cli.js", "status"]
    elif change == "http":
        config["HTTP_PORT"] = "9000"
    with pytest.raises(ValueError):
        check_paper(docs)

@pytest.mark.parametrize("change", ["init", "pvc", "monitor", "service", "mount", "selector", "template", "directory"])
def test_paper_gate_binds_the_state_writer_and_observation_endpoints(change):
    docs, spec, pod, config = rendered_paper()
    if change == "init":
        pod["initContainers"][0]["command"] = ["node", "dist/cli.js", "daemon"]
    elif change == "pvc":
        pod["volumes"][0]["persistentVolumeClaim"]["claimName"] = "other"
    elif change == "mount":
        pod["containers"][0]["volumeMounts"] = []
    elif change == "monitor":
        next(row for row in docs if row["kind"] == "ServiceMonitor")["spec"]["endpoints"][0]["port"] = "admin"
    elif change == "service":
        next(row for row in docs if row["kind"] == "Service")["spec"]["ports"][0]["targetPort"] = "admin"
    elif change == "selector":
        spec["template"]["metadata"]["labels"]["app.kubernetes.io/name"] = "unmatched"
    elif change == "template":
        target = next(row for row in docs if row["kind"] == "ExternalSecret" and
                      row["spec"]["target"]["name"] == "jlp-watch-addresses")["spec"]["target"]
        target["template"] = {"data": {"ORIGIN": "unrelated"}}
    elif change == "directory":
        config["STATE_DIR"] = "/tmp"
    with pytest.raises(ValueError):
        check_paper(docs)


@pytest.mark.parametrize("role", ["containers", "initContainers"])
@pytest.mark.parametrize("field,value", [
    ("workingDir", "/"), ("startupProbe", {"httpGet": {"port": "http", "path": "/wrong"}}),
    ("restartPolicy", "Always"), ("lifecycle", {"postStart": {"exec": {"command": ["node"]}}}),
])
def test_probe_schedule_and_image_working_directory_cannot_be_overridden(role, field, value):
    docs, _, pod, _ = rendered_paper()
    pod[role][0][field] = value
    with pytest.raises(ValueError):
        check_paper(docs)

@pytest.mark.parametrize("change", ["namespace", "sidecar", "injection", "root", "selector"])
def test_profile_remains_in_the_reviewed_namespace_and_process_context(change):
    docs, spec, pod, _ = rendered_paper()
    if change == "namespace":
        next(row for row in docs if row["kind"] == "NetworkPolicy")["metadata"]["namespace"] = "other"
    elif change == "sidecar":
        pod["ephemeralContainers"] = [{"name": "other"}]
    elif change == "injection":
        spec["template"]["metadata"]["annotations"]["linkerd.io/inject"] = "enabled"
    elif change == "root":
        pod["containers"][0]["securityContext"]["runAsUser"] = 0
    elif change == "selector":
        network = next(row for row in docs if row["kind"] == "NetworkPolicy")["spec"]
        network["podSelector"]["matchExpressions"] = [{"key": "other", "operator": "Exists"}]
    with pytest.raises(ValueError):
        check_paper(docs)


def test_required_policy_uses_target_branch_not_candidate_code():
    workflow = load(ROOT / ".github/workflows/jlp-paper-policy.yaml")
    assert workflow["permissions"] == {"contents": "read"}
    events = workflow.get("on", workflow.get(True))
    assert set(events) == {"pull_request", "merge_group"}
    base, candidate, _, render, enforce = workflow["jobs"]["policy"]["steps"]
    assert base["with"]["path"] == "policy"
    assert "github.event.pull_request.base.sha" in base["with"]["ref"]
    assert "github.event.merge_group.base_sha" in base["with"]["ref"]
    assert candidate["with"]["path"] == "candidate"
    for step in (base, candidate):
        assert step["with"]["persist-credentials"] is False
    assert "kustomize candidate/workloads/jlp-hedge-bot" in render["run"]
    code = enforce["run"]
    assert 'git -C policy rev-parse HEAD' in code and 'base = Path("policy/scripts/check_jlp_paper.py")' in code
    assert 'str(base), str(paper)' in code and 'str(candidate),' not in code
    assert 'base.read_bytes() != candidate.read_bytes()' in code and 'get("replicas") != 0' in code

@pytest.mark.parametrize("kind", ["field", "object", "key", "third", "inject", "template", "merge", "reference",
                                  "ip", "operator", "publish", "telegram", "origin"])
def test_watcher_cannot_request_other_fields_or_widen_trust(kind):
    docs, _, pod, cfg = rendered_paper()
    watch, = [r["spec"] for r in docs if r["kind"] == "ExternalSecret" and
              r["spec"]["target"]["name"] == "jlp-watch-addresses"]
    refs = watch["data"]
    if kind == "field":
        refs[-1]["remoteRef"]["property"] = "ciphertext"
    elif kind == "object":
        del refs[0]["remoteRef"]["property"]
    elif kind == "key":
        refs[0]["remoteRef"]["key"] = "OTHER"
    elif kind == "third":
        refs.append(refs[0].copy())
    elif kind == "inject":
        watch["dataFrom"] = [{"extract": {"key": "other"}}]
    elif kind == "template":
        watch["target"]["template"]["data"]["MORE"] = "bad"
    elif kind == "merge":
        watch["target"]["template"]["mergePolicy"] = "Merge"
    elif kind == "reference":
        pod["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]["optional"] = True
    elif kind == "ip":
        cfg["ADMIN_CLIENT_IP"] = "192.0.2.18"
    elif kind == "operator":
        cfg["ADMIN_OPERATOR_USERNAME"] = "user"
    elif kind == "publish":
        cfg["ADMIN_CONTROL_ENABLED"] = "true"
    elif kind == "telegram":
        pod["containers"][0]["env"].append({"name": "TELEGRAM_CHAT_ID", "valueFrom": {}})
    elif kind == "origin":
        cfg["ADMIN_ALLOWED_ORIGIN"] = "https://wrong.test"
    with pytest.raises(ValueError):
        check_paper(docs)


@pytest.mark.parametrize("change", ["membership", "ip", "ip-repeat", "depth", "endpoint", "extra", "proto", "authip", "authrule"])
def test_authentik_role_and_both_address_filters(change):
    import copy
    config = load(AUTH / "authentik-blueprints.yaml")
    routes, callback = active_routes()
    def validate():
        check_auth([config, *callback], routes, active=True)
    validate()
    if change == "membership":
        text = config["data"]["homelab-sso.yaml"]
        before, after = text.split("id: jlp-operators", 1)
        config["data"]["homelab-sso.yaml"] = before + "id: jlp-operators" + after.replace("akadmin", "some-user", 1)
    elif change == "ip":
        routes[0]["spec"]["ipAllowList"]["sourceRange"] = ["0.0.0.0/0"]
    elif change == "ip-repeat":
        routes[0]["spec"]["ipAllowList"]["sourceRange"].append("192.0.2.17/32")
    elif change == "depth":
        routes[0]["spec"]["ipAllowList"]["ipStrategy"]["depth"] = 2
    elif change == "endpoint":
        routes[2]["spec"]["forwardAuth"]["address"] = "https://wrong.test"
    elif change == "extra":
        routes.append(copy.deepcopy(routes[1]))
    elif change == "proto":
        routes[-1]["spec"]["routes"][0]["match"] = "Host(`jlp.dummysui.monster`)"
    elif change == "authip":
        callback[0]["spec"]["ipAllowList"]["sourceRange"] = ["0.0.0.0/0"]
    elif change == "authrule":
        callback[-1]["spec"]["routes"][0]["middlewares"] = []
    with pytest.raises(ValueError):
        validate()

@pytest.mark.parametrize("index", range(9))
def test_public_https_requires_every_excluded_network(index):
    docs, _, _, _ = rendered_paper()
    net = next(row for row in docs if row["kind"] == "NetworkPolicy")["spec"]
    denied = net["egress"][1]["to"][0]["ipBlock"]["except"]
    assert len(denied) == 9
    del denied[index]
    with pytest.raises(ValueError, match="unsafe egress"):
        check_paper(docs)

def pacifica_docs(live=False, prefunded="10", activation=False):
    docs, spec, pod, config = rendered_paper()
    bot, = pod["containers"]
    spec["replicas"] = 1
    digest = "sha256:" + "5" * 64
    for container in pod["containers"] + pod["initContainers"]:
        container["image"] = container["image"].replace(RETIRED, digest)
    image = bot["image"]
    revision, run = "b" * 40, "456/1"
    spec["template"]["metadata"]["annotations"].update({
        HOST + "/revision": revision, HOST + "/build": run,
    })
    config.pop("HL_ALLOW_MASTER_KEY", None)
    config.update(PLAN_B, ADMIN_CONTROL_ENABLED="true", PLAN_B_IMAGE_DIGEST=digest)
    if activation:
        config.update(ACTIVATION_LIMITS)
        config.update({
            "PACIFICA_PREFUNDED_USDC": "10",
            "PACIFICA_ACTIVATION_ONLY": "true",
            "AUTO_OPEN": "false",
        })
        config.pop("PACIFICA_ALLOW_OWNER_SIGNING", None)
    else:
        config.update(PACIFICA_PREFUNDED_USDC=prefunded, AUTO_OPEN="true")
        config.pop("PACIFICA_ACTIVATION_ONLY", None)
    bot["env"] = bot["env"][:1]
    with_history_rpc(docs, pod, config)
    pod["initContainers"][0]["args"][-1] = "init-state-volume"
    watch = next(row["spec"] for row in docs if row["metadata"]["name"] == WATCH)
    watch["data"] = watch["data"][:1]
    watch["target"]["template"]["data"].pop("HL_MASTER_ADDRESS", None)
    if live:
        config.update(SIGNER_PATH_FIELDS if activation else SIGNER_FIELDS, LIVE_ENABLED="true")
        if activation:
            config.pop("PACIFICA_ALLOW_OWNER_SIGNING", None)
        pod["volumes"].append(deepcopy(SIGNER_VOLUME))
        bot["volumeMounts"].append(deepcopy(SIGNER_MOUNT))
        docs.append({
            "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
            "metadata": {"name": SIGNER, "namespace": "jlp-hedge-bot"},
            "spec": deepcopy(SIGNER_SPEC),
        })
    else:
        config["LIVE_ENABLED"] = "false"
    for obj in active_routes()[0]:
        obj["metadata"]["namespace"] = "jlp-hedge-bot"
        docs.append(obj)
    return docs, pod, config, f"{image} {revision} {run}"


def approved_identity():
    routes, callback = active_routes()
    return check_auth([load(AUTH / "authentik-blueprints.yaml"),
                       load(AUTH / "authentik-config-externalsecret.yaml"), *callback], routes, active=True)


def test_separate_production_receipt_for_the_complete_manifest():
    docs, _, _, release = pacifica_docs()
    check_paper(docs, release)
    paper = live_approval(docs, release, approved_identity())
    docs, pod, _, release = pacifica_docs(True)
    receipt = live_approval(docs, release, approved_identity())
    check_paper(docs, release, receipt, approved_identity())
    for wrong in ("", release, paper, receipt + " ", receipt.replace("456/1", "456/2")):
        with pytest.raises(ValueError):
            check_paper(docs, release, wrong, approved_identity())
    with pytest.raises(ValueError):
        check_paper(docs, "", receipt, approved_identity())
    pod["containers"][0]["resources"]["limits"]["cpu"] = "10"
    with pytest.raises(ValueError, match="separate LIVE"):
        check_paper(docs, release, receipt, approved_identity())


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("field,value", [
    ("HEDGE_VENUE", "hyperliquid"), ("EXECUTION_CAPITAL_USD", "1001"),
    ("PLAN_B_DEPLOYMENT", "false"), ("PLAN_B_PUBLIC_HISTORY", "false"),
    ("PACIFICA_PREFUNDED_USDC", "5"), ("PACIFICA_PREFUNDED_USDC", "11"),
    ("PACIFICA_ACTIVATION_ONLY", "false"), ("COMPARE_JLP_ROUTES", "false"),
    ("PLAN_B_IMAGE_DIGEST", "sha256:" + "7"*64), ("TARGET_LEVERAGE", "1.7"),
    ("ADMIN_REQUIRE_AUTH", "false"), ("ADMIN_OPERATOR_USERNAME", "other"),
    ("ADMIN_CLIENT_IP", "127.0.0.1"), ("AUTO_OPEN", "false"),
    ("AUTO_LOOP_REBALANCE", "true"),
    ("SOLANA_PASSPHRASE_FILE", "/tmp/file"), ("HL_MASTER_ADDRESS", "other"),
    ("PACIFICA_ALLOW_OWNER_SIGNING", "false"), ("MAX_DAILY_TRADES", "25"),
    ("UNKNOWN_FIELD", "true"),
])
def test_pacifica_policy_blocks_unsafe_manifest_even_with_matching_receipt(live, field, value):
    docs, _, config, release = pacifica_docs(live)
    config[field] = value
    with pytest.raises(ValueError):
        check_paper(docs, release, live_approval(docs, release, approved_identity()), approved_identity())


@pytest.mark.parametrize("mutation", [
    "key", "agent", "subpath", "mode", "mount", "writable", "init", "watch", "secret", "selector",
])
def test_live_can_only_mount_the_approved_solana_files(mutation):
    docs, pod, _, release = pacifica_docs(True)
    signer = next(o["spec"] for o in docs if o["metadata"]["name"] == SIGNER)
    bot = pod["containers"][0]
    if mutation == "key":
        signer["data"][0]["remoteRef"]["key"] = "OTHER"
    elif mutation == "agent":
        signer["data"].append({"secretKey": "evm"})
    elif mutation == "subpath":
        bot["volumeMounts"][-1]["subPath"] = "other"
    elif mutation == "mode":
        pod["volumes"][-1]["secret"]["defaultMode"] = 0o444
    elif mutation == "mount":
        bot["volumeMounts"][-1]["mountPath"] = "/app"
    elif mutation == "writable":
        bot["volumeMounts"][-1]["readOnly"] = False
    elif mutation == "init":
        pod["initContainers"][0]["volumeMounts"].append(SIGNER_MOUNT)
    elif mutation == "watch":
        bot["env"][0]["valueFrom"]["secretKeyRef"]["name"] = SIGNER
    elif mutation == "secret":
        signer["target"]["template"] = {"type": "Opaque"}
    elif mutation == "selector":
        pod["volumes"][-1]["secret"]["secretName"] = "other"
    with pytest.raises(ValueError):
        check_paper(docs, release, live_approval(docs, release, approved_identity()), approved_identity())

@pytest.mark.parametrize("index", range(8))
def test_approval_binds_every_jlp_identity_component(index):
    profile, _, _, release = pacifica_docs(True)
    identity = approved_identity()
    signed = live_approval(profile, release, identity)
    with pytest.raises(ValueError, match="identity"):
        check_paper(profile, release, signed)
    identity[index] = {"modified": True}
    with pytest.raises(ValueError, match="separate LIVE"):
        check_paper(profile, release, signed, identity)


def test_operator_requires_unique_blueprint_and_outpost_membership():
    config = load(AUTH / "authentik-blueprints.yaml")
    routes, callback = active_routes()
    with pytest.raises(ValueError, match="unique"):
        check_auth([config, deepcopy(config), *callback], routes, active=True)
    data = config["data"]
    data["homelab-sso.yaml"] = data["homelab-sso.yaml"].replace("- !KeyOf jlp-forward-provider", "- !KeyOf other")
    with pytest.raises(ValueError, match="outpost"):
        check_auth([config, *callback], routes, active=True)

@pytest.mark.parametrize("changed", ["flow", "env", "projection", "source"])
def test_rendered_blueprint_and_loader_must_match_live_approval(changed):
    profile, _, _, release = pacifica_docs(True)
    signed = live_approval(profile, release, approved_identity())
    source = load(AUTH / "authentik-blueprints.yaml")
    loader = load(AUTH / "authentik-config-externalsecret.yaml")
    routes, callback = active_routes()
    blueprint = source["data"]["homelab-sso.yaml"]
    if changed == "flow":
        assert "flow" in blueprint
        source["data"]["homelab-sso.yaml"] = blueprint.replace("flow", "replaced-flow", 1)
    if changed == "env":
        assert "!Env " in blueprint
        source["data"]["homelab-sso.yaml"] = blueprint.replace("!Env ", "!Env NEW_", 1)
    if changed == "projection":
        loader["spec"]["target"]["name"] = "elsewhere"
    if changed == "source":
        source["metadata"]["annotations"] = {"deployment": "changed"}
    identity = check_auth([source, loader, *callback], routes, active=True)
    with pytest.raises(ValueError, match="separate LIVE"):
        check_paper(profile, release, signed, identity)


@pytest.mark.parametrize("live", [False, True])
def test_regular_pacifica_requires_ten_even_with_fresh_approval(live):
    docs, _, config, release = pacifica_docs(live)
    identity = approved_identity()
    assert config["PACIFICA_PREFUNDED_USDC"] == "10"
    assert "PACIFICA_ACTIVATION_ONLY" not in config
    assert config["AUTO_OPEN"] == "true"
    receipt = live_approval(docs, release, identity) if live else ""
    check_paper(docs, release, receipt, identity)
    with pytest.raises(ValueError):
        check_paper(docs, "", "", identity)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("amount", ["0", "1", "9", "10.0", "11", None])
def test_trading_profile_cannot_skip_initial_payment(live, amount):
    docs, _, config, release = pacifica_docs(live)
    identity = approved_identity()
    if amount is None:
        del config["PACIFICA_PREFUNDED_USDC"]
    else:
        config["PACIFICA_PREFUNDED_USDC"] = amount
    approval = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError, match="requires ten USDC"):
        check_paper(docs, release, approval, identity)


@pytest.mark.parametrize("live", [False, True])
def test_activation_profile_renders_with_exact_cap_and_no_owner_signing(live):
    docs, pod, config, release = pacifica_docs(live, activation=True)
    identity = approved_identity()
    assert config["PACIFICA_ACTIVATION_ONLY"] == "true"
    assert config["PACIFICA_PREFUNDED_USDC"] == "10"
    assert all(config[key] == value for key, value in ACTIVATION_LIMITS.items())
    assert config["EXECUTION_CAPITAL_USD"] == "1000"
    assert config["AUTO_OPEN"] == "false"
    assert config["AUTO_LOOP_REBALANCE"] == "false"
    assert config["LIVE_ENABLED"] == ("true" if live else "false")
    assert "PACIFICA_ALLOW_OWNER_SIGNING" not in config
    assert set(SIGNER_FIELDS).intersection(config) == (
        set(SIGNER_PATH_FIELDS) if live else set()
    )
    signers = [o for o in docs if o["kind"] == "ExternalSecret" and o["metadata"]["name"] == SIGNER]
    if live:
        assert len(signers) == 1 and signers[0]["spec"] == SIGNER_SPEC
        assert pod["volumes"][-1] == SIGNER_VOLUME
        assert pod["containers"][0]["volumeMounts"][-1] == SIGNER_MOUNT
        receipt = live_approval(docs, release, identity)
        check_paper(docs, release, receipt, identity)
        with pytest.raises(ValueError, match="separate LIVE"):
            check_paper(docs, release, "", identity)
    else:
        assert not signers
        assert "solana-signer" not in {v["name"] for v in pod["volumes"]}
        check_paper(docs, release)
    with pytest.raises(ValueError):
        check_paper(docs, "", "", identity)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("field,value", [
    ("PACIFICA_ACTIVATION_ONLY", "false"),
    ("PACIFICA_ACTIVATION_ONLY", "TRUE"),
    ("PACIFICA_ACTIVATION_ONLY", "1"),
    ("PACIFICA_PREFUNDED_USDC", "0"),
    ("PACIFICA_PREFUNDED_USDC", "9"),
    ("PACIFICA_PREFUNDED_USDC", "11"),
    ("EXECUTION_CAPITAL_USD", "999"),
    ("EXECUTION_CAPITAL_USD", "1001"),
    ("AUTO_OPEN", "true"),
    ("AUTO_LOOP_REBALANCE", "true"),
    ("HEDGE_VENUE", "hyperliquid"),
    ("MAX_SINGLE_TRADE_USD", "10000"),
    ("MAX_DAILY_TURNOVER_USD", "20000"),
    ("MAX_DAILY_TRADES", "2"),
    ("MAX_DAILY_TRADES", "24"),
    ("MAX_SINGLE_TRADE_USD", "21"),
    ("MAX_SINGLE_TRADE_USD", "2000"),
    ("MAX_DAILY_TURNOVER_USD", "101"),
    ("MAX_DAILY_TURNOVER_USD", "10000"),
    ("MAX_BORROW_APR_PCT", "0"),
    ("MAX_DAILY_TRADES", "23"),
    ("MAX_DAILY_TRADES", "25"),
    ("MIN_ACTION_COOLDOWN_SEC", "0"),
    ("TARGET_LEVERAGE", "1.7"),
    ("MIN_LEVERAGE", "1.0"),
    ("MAX_LEVERAGE", "2.0"),
    ("WARN_LTV_PCT", "60"),
    ("EMERGENCY_LTV_PCT", "70"),
    ("WARN_HL_LEVERAGE", "2.8"),
    ("WARN_HL_LIQ_DIST_PCT", "30"),
    ("MIN_HL_LIQ_DIST_PCT", "20"),
    ("DELTA_DRIFT_PCT", "5"),
    ("MIN_REBALANCE_USD", "10"),
    ("MAX_BORROW_APR_PCT", "19"),
    ("ADMIN_CONTROL_ENABLED", "false"),
    ("ADMIN_REQUIRE_AUTH", "false"),
    ("ADMIN_OPERATOR_USERNAME", "other"),
    ("ADMIN_CLIENT_IP", "127.0.0.1"),
    ("ADMIN_ALLOWED_ORIGIN", "https://wrong.test"),
    ("SOLANA_PASSPHRASE_FILE", "/tmp/file"),
    ("SOLANA_KEYSTORE_FILE", "/tmp/file"),
    ("PACIFICA_ALLOW_OWNER_SIGNING", "true"),
    ("PACIFICA_ALLOW_OWNER_SIGNING", "false"),
    ("UNEXPECTED_FIELD", "true"),
])
def test_activation_rejects_unsafe_or_relaxed_settings(live, field, value):
    docs, _, config, release = pacifica_docs(live, activation=True)
    config[field] = value
    identity = approved_identity()
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("leak", ["key", "passphrase", "allow", "mount", "volume", "secret"])
def test_activation_paper_carries_no_signer_material(leak):
    docs, pod, config, release = pacifica_docs(False, activation=True)
    bot, = pod["containers"]
    if leak == "key":
        config["SOLANA_KEYSTORE_FILE"] = SIGNER_PATH_FIELDS["SOLANA_KEYSTORE_FILE"]
    elif leak == "passphrase":
        config["SOLANA_PASSPHRASE_FILE"] = SIGNER_PATH_FIELDS["SOLANA_PASSPHRASE_FILE"]
    elif leak == "allow":
        config["PACIFICA_ALLOW_OWNER_SIGNING"] = "true"
    elif leak == "mount":
        bot["volumeMounts"].append(deepcopy(SIGNER_MOUNT))
    elif leak == "volume":
        pod["volumes"].append(deepcopy(SIGNER_VOLUME))
    elif leak == "secret":
        docs.append({
            "kind": "ExternalSecret", "apiVersion": "external-secrets.io/v1",
            "metadata": {"name": SIGNER, "namespace": "jlp-hedge-bot"},
            "spec": deepcopy(SIGNER_SPEC),
        })
    with pytest.raises(ValueError):
        check_paper(docs, release)


@pytest.mark.parametrize("mutation", [
    "key_missing", "pass_missing", "key_value", "signer_key", "signer_mode",
    "mount_path", "volume_name", "allow_true", "allow_false", "extra_signer",
])
def test_activation_live_requires_exact_signer_without_owner_signing(mutation):
    docs, pod, config, release = pacifica_docs(True, activation=True)
    signer = next(o["spec"] for o in docs
                  if o["kind"] == "ExternalSecret" and o["metadata"]["name"] == SIGNER)
    bot = pod["containers"][0]
    if mutation == "key_missing":
        del config["SOLANA_KEYSTORE_FILE"]
    elif mutation == "pass_missing":
        del config["SOLANA_PASSPHRASE_FILE"]
    elif mutation == "key_value":
        config["SOLANA_KEYSTORE_FILE"] = "/tmp/other"
    elif mutation == "signer_key":
        signer["data"][0]["remoteRef"]["key"] = "OTHER"
    elif mutation == "signer_mode":
        pod["volumes"][-1]["secret"]["defaultMode"] = 0o444
    elif mutation == "mount_path":
        bot["volumeMounts"][-1]["mountPath"] = "/app"
    elif mutation == "volume_name":
        pod["volumes"][-1]["secret"]["secretName"] = "other"
    elif mutation == "allow_true":
        config["PACIFICA_ALLOW_OWNER_SIGNING"] = "true"
    elif mutation == "allow_false":
        config["PACIFICA_ALLOW_OWNER_SIGNING"] = "false"
    elif mutation == "extra_signer":
        signer["data"].append({"secretKey": "evm"})
    identity = approved_identity()
    receipt = live_approval(docs, release, identity)
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("prefunded", ["0", "10"])
@pytest.mark.parametrize("field,value", [
    ("PACIFICA_ALLOW_OWNER_SIGNING", "true"),
    ("PACIFICA_ALLOW_OWNER_SIGNING", "false"),
    ("SOLANA_KEYSTORE_FILE", SIGNER_PATH_FIELDS["SOLANA_KEYSTORE_FILE"]),
    ("SOLANA_PASSPHRASE_FILE", SIGNER_PATH_FIELDS["SOLANA_PASSPHRASE_FILE"]),
])
def test_paper_profile_never_accepts_signer_fields(field, value, prefunded):
    docs, _, config, release = pacifica_docs(False, prefunded=prefunded)
    config[field] = value
    with pytest.raises(ValueError):
        check_paper(docs, release)


@pytest.mark.parametrize("prefunded", ["0", "10"])
@pytest.mark.parametrize("state", ["missing", "false", "TRUE"])
def test_regular_live_requires_exact_owner_signing_flag(prefunded, state):
    docs, _, config, release = pacifica_docs(True, prefunded=prefunded)
    if state == "missing":
        del config["PACIFICA_ALLOW_OWNER_SIGNING"]
    elif state == "false":
        config["PACIFICA_ALLOW_OWNER_SIGNING"] = "false"
    else:
        config["PACIFICA_ALLOW_OWNER_SIGNING"] = "TRUE"
    identity = approved_identity()
    receipt = live_approval(docs, release, identity)
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("key", ["MAX_DAILY_TRADES", "MAX_SINGLE_TRADE_USD", "MAX_DAILY_TURNOVER_USD"])
def test_dormant_pacifica_rejects_activation_budget(key):
    docs, _, _, config = rendered_paper()
    check_paper(docs)
    assert config[key] == PLAN_B[key]
    config[key] = ACTIVATION_LIMITS[key]
    with pytest.raises(ValueError, match="Plan B capital or runtime settings"):
        check_paper(docs)


def test_dormant_pacifica_requires_zero_prefund_and_no_activation():
    docs, _, _, config = rendered_paper()
    check_paper(docs)
    config["PACIFICA_PREFUNDED_USDC"] = "10"
    with pytest.raises(ValueError):
        check_paper(docs)
    config["PACIFICA_PREFUNDED_USDC"] = "0"
    config["PACIFICA_ACTIVATION_ONLY"] = "true"
    with pytest.raises(ValueError):
        check_paper(docs)
    config["PACIFICA_PREFUNDED_USDC"] = "10"
    with pytest.raises(ValueError):
        check_paper(docs)


def test_live_receipts_do_not_transfer_between_zero_ten_and_activation_profiles():
    identity = approved_identity()
    profiles = [
        pacifica_docs(True, prefunded="0"),
        pacifica_docs(True, prefunded="10"),
        pacifica_docs(True, activation=True),
    ]
    receipts = []
    for docs, _, _, release in profiles:
        receipt = live_approval(docs, release, identity)
        receipts.append(receipt)
        if len(receipts) == 1:
            with pytest.raises(ValueError, match="requires ten USDC"):
                check_paper(docs, release, receipt, identity)
        else:
            check_paper(docs, release, receipt, identity)
    assert len(set(receipts)) == len(profiles)
    for index, (docs, _, _, release) in enumerate(profiles):
        for other, receipt in enumerate(receipts):
            if other == index:
                continue
            with pytest.raises(ValueError, match="separate LIVE"):
                check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("index", range(8))
def test_activation_live_receipt_binds_each_identity_component(index):
    docs, _, _, release = pacifica_docs(True, activation=True)
    identity = approved_identity()
    receipt = live_approval(docs, release, identity)
    check_paper(docs, release, receipt, identity)
    changed = deepcopy(identity)
    changed[index] = {"modified": True}
    with pytest.raises(ValueError, match="separate LIVE"):
        check_paper(docs, release, receipt, changed)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("activation", [False, True])
def test_prior_pacifica_grant_cannot_restart_a_keeper(live, activation):
    # Recreate the actual .5 grant. Even an exact manifest receipt cannot
    # authorize the retired image with the new archival projection.
    docs, pod, config, _ = pacifica_docs(live, activation=activation)
    digest = "sha256:f094b901820ba7a9799ad073fa7d1484a410350e17787551f2836d92d6700d03"
    revision = "51a36bb9641df7894d15a8f1fcb033e4e5959d96"
    run = "50644706172/1"
    for container in pod["containers"] + pod["initContainers"]:
        container["image"] = container["image"].split("@")[0] + "@" + digest
    spec = next(doc["spec"] for doc in docs if doc["kind"] == "Deployment")
    spec["template"]["metadata"]["annotations"].update({
        HOST + "/revision": revision, HOST + "/build": run,
    })
    config["PLAN_B_IMAGE_DIGEST"] = digest
    release = f'{pod["containers"][0]["image"]} {revision} {run}'
    identity = approved_identity()
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError, match="unaccepted image"):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("live,activation", [
    (False, False), (True, False), (False, True), (True, True),
])
def test_new_profiles_still_require_matching_release_tuple(live, activation):
    docs, _, _, release = pacifica_docs(live, prefunded="10", activation=activation)
    identity = approved_identity()
    receipt = live_approval(docs, release, identity) if live else ""
    check_paper(docs, release, receipt, identity)
    wrong_tuple = release.replace("456/1", "456/2")
    wrong_revision = release.replace("b" * 40, "c" * 40)
    wrong_image = release.replace("5" * 64, "6" * 64)
    for wrong in ("", wrong_tuple, wrong_revision, wrong_image):
        with pytest.raises(ValueError):
            check_paper(docs, wrong, receipt, identity)
    if live:
        with pytest.raises(ValueError, match="separate LIVE"):
            check_paper(docs, release, live_approval(docs, wrong_tuple, identity), identity)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("mutation", [
    "probe", "network", "root", "extra_resource", "unexpected_secret", "role",
])
def test_activation_cannot_bypass_existing_isolation_or_probe_rules(live, mutation):
    docs, pod, config, release = pacifica_docs(live, activation=True)
    bot = pod["containers"][0]
    if mutation == "probe":
        bot["readinessProbe"]["httpGet"]["path"] = "/healthz"
    elif mutation == "network":
        network = next(r for r in docs if r["kind"] == "NetworkPolicy")["spec"]
        network["egress"] = [{}]
    elif mutation == "root":
        pod["securityContext"]["runAsUser"] = 0
    elif mutation == "extra_resource":
        docs.append({"kind": "Job", "metadata": {"namespace": "jlp-hedge-bot"}})
    elif mutation == "unexpected_secret":
        bot["env"].append({"name": "TELEGRAM_CHAT_ID", "valueFrom": {}})
    elif mutation == "role":
        config["ADMIN_OPERATOR_USERNAME"] = "other"
    identity = approved_identity()
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)

@pytest.mark.parametrize("activation", [False, True])
@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("change", [
    "primary", "config", "optional", "signer", "url", "source", "scope", "projection", "refresh",
    "mutable", "type", "extra", "reference", "missing", "extra_input", "init", "extra_key", "merge",
])
@pytest.mark.parametrize("name,key,index", [(HISTORY, FALLBACK, 1), (ALCHEMY, PRIMARY, 2), (ALCHEMY_SECOND, SECOND, 3)])
def test_archive_is_exact_and_isolated_even_with_approval(activation, live, change, name, key, index):
    docs, pod, config, release = pacifica_docs(live, "10", activation)
    bot, = pod["containers"]
    resource = next(r for r in docs if r["metadata"]["name"] == name)
    spec = resource["spec"]
    template = spec["target"]["template"]
    ref = bot["env"][index]["valueFrom"]["secretKeyRef"]
    if change == "primary":
        config["SOLANA_RPC_URL"] = "https://mainnet.helius-rpc.com"
    elif change == "config":
        config[FALLBACK] = "https://solana-rpc.publicnode.com"
    elif change == "optional":
        ref["optional"] = False
    elif change == "signer":
        ref["name"] = SIGNER
    elif change == "url":
        old = template["data"][key]
        template["data"][key] = old.replace("https://", "https://example.invalid/") if "https://" in old else old + "!"
    elif change == "source":
        spec["data"][0]["remoteRef"]["key"] = "JLP_SOLANA_KEYSTORE_JSON"
    elif change == "scope":
        spec["secretStoreRef"]["name"] = "other"
    elif change == "projection":
        template["data"][key] = "{{ .rpc }}"
    elif change == "refresh":
        spec["refreshPolicy"] = "Periodic"
    elif change == "mutable":
        spec["target"]["immutable"] = False
    elif change == "type":
        spec["target"]["immutable"] = 1
    elif change == "extra":
        docs.append(deepcopy(resource))
    elif change == "reference":
        bot["env"].pop(index)
    elif change == "missing":
        docs.remove(resource)
    elif change == "extra_input":
        spec["data"].append({"secretKey": "unrelated", "remoteRef": {"key": "other"}})
    elif change == "init":
        pod["initContainers"][0]["env"] = [deepcopy(bot["env"][index])]
    elif change == "extra_key":
        template["data"]["other"] = "{{ .rpc }}"
    elif change == "merge":
        template["mergePolicy"] = "Merge"
    identity = approved_identity() if live else None
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


def test_dormant_profile_does_not_sync_history_credentials():
    docs, _, pod, cfg = rendered_paper()
    with_history_rpc(docs, pod, cfg)
    with pytest.raises(ValueError):
        check_paper(docs)

@pytest.mark.parametrize("activation", [False, True])
@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("change", ["volume", "clone", "class", "retention", "size", "owner"])
def test_cannot_rebind_the_original_ledger_even_with_fresh_approval(activation, live, change):
    docs, _, _, release = pacifica_docs(live, "10", activation)
    claim, = [r for r in docs if r["kind"] == "PersistentVolumeClaim"]
    if change == "volume":
        claim["spec"]["volumeName"] = "other"
    elif change == "clone":
        claim["spec"]["dataSource"] = {"kind": "PersistentVolumeClaim", "name": "other"}
    elif change == "class":
        claim["spec"]["storageClassName"] = "other"
    elif change == "retention":
        del claim["metadata"]["annotations"]["argocd.argoproj.io/sync-options"]
    elif change == "size":
        claim["spec"]["resources"]["requests"]["storage"] = "2Gi"
    elif change == "owner":
        claim["metadata"]["ownerReferences"] = [{"kind": "ReplicaSet", "name": "other"}]
    identity = approved_identity() if live else None
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)

@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("activation", [True, False])
@pytest.mark.parametrize("change", ["order", "unselected", "swap", "wrong-origin", "duplicate-remote", "second-origin", "second-remote"])
def test_pinned_provider_pair(live, activation, change):
    docs, pod, config, release = pacifica_docs(live, "10", activation)
    refs = pod["containers"][0]["env"]
    if change == "order":
        config[PAIR] = "helius-alchemy"
    elif change == "unselected":
        del config[PAIR]
    elif change == "swap":
        refs[1]["valueFrom"], refs[2]["valueFrom"] = refs[2]["valueFrom"], refs[1]["valueFrom"]
    elif change == "wrong-origin":
        refs[2]["valueFrom"]["secretKeyRef"]["name"] = HISTORY
    elif change == "duplicate-remote":
        resource = next(r for r in docs if r["metadata"]["name"] == ALCHEMY)
        resource["spec"]["data"][0]["remoteRef"]["key"] = "JLP_HELIUS_API_KEY"
    elif change == "second-origin":
        refs[3]["valueFrom"]["secretKeyRef"]["name"] = ALCHEMY
    elif change == "second-remote":
        resource = next(r for r in docs if r["metadata"]["name"] == ALCHEMY_SECOND)
        resource["spec"]["data"][0]["remoteRef"]["key"] = "JLP_ALCHEMY_API_KEY"
    identity = approved_identity() if live else None
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("activation", [False, True])
@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("change", [
    "config_token", "config_chat", "optional", "signer", "template", "source_token", "source_chat",
    "scope", "refresh", "mutable", "type", "extra", "missing_env", "missing_resource",
    "extra_input", "init", "extra_key", "merge", "swap_env",
])
def test_telegram_projection_is_exact_and_isolated_even_with_approval(activation, live, change):
    docs, pod, config, release = pacifica_docs(live, "10", activation)
    bot, = pod["containers"]
    resource = next(r for r in docs if r["metadata"]["name"] == TELEGRAM)
    spec = resource["spec"]
    template = spec["target"]["template"]
    if change == "config_token":
        config[TG_TOKEN] = "123456:invalid"
    elif change == "config_chat":
        config[TG_CHAT] = "123456"
    elif change == "optional":
        bot["env"][4]["valueFrom"]["secretKeyRef"]["optional"] = True
    elif change == "signer":
        bot["env"][4]["valueFrom"]["secretKeyRef"]["name"] = SIGNER
    elif change == "template":
        template["data"][TG_TOKEN] = "{{ .token }}"
    elif change == "source_token":
        spec["data"][0]["remoteRef"]["key"] = "JLP_SOLANA_KEYSTORE_JSON"
    elif change == "source_chat":
        spec["data"][1]["remoteRef"]["key"] = "JLP_SOLANA_KEYSTORE_PASSPHRASE"
    elif change == "scope":
        spec["secretStoreRef"]["name"] = "other"
    elif change == "refresh":
        spec["refreshPolicy"] = "Periodic"
    elif change == "mutable":
        spec["target"]["immutable"] = False
    elif change == "type":
        spec["target"]["immutable"] = 1
    elif change == "extra":
        docs.append(deepcopy(resource))
    elif change == "missing_env":
        bot["env"].pop(5)
    elif change == "missing_resource":
        docs.remove(resource)
    elif change == "extra_input":
        spec["data"].append({"secretKey": "unrelated", "remoteRef": {"key": "other"}})
    elif change == "init":
        pod["initContainers"][0]["env"] = [deepcopy(bot["env"][4])]
    elif change == "extra_key":
        template["data"]["other"] = "{{ .token }}"
    elif change == "merge":
        template["mergePolicy"] = "Merge"
    elif change == "swap_env":
        bot["env"][4], bot["env"][5] = bot["env"][5], bot["env"][4]
    identity = approved_identity() if live else None
    receipt = live_approval(docs, release, identity) if live else ""
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


def bind_quota_release(docs, pod, cfg, release):
    image, revision, run = release.split()
    cfg["PLAN_B_IMAGE_DIGEST"] = image.split("@")[1]
    for c in pod["containers"] + pod["initContainers"]:
        c["image"] = image
    dep = next(d for d in docs if d["kind"] == "Deployment")
    dep["spec"]["template"]["metadata"]["annotations"].update({
        HOST + "/revision": revision, HOST + "/build": run,
    })


def approved_quota_profile():
    docs, pod, cfg, _ = pacifica_docs(live=True)
    release = (
        "ghcr.io/web3-frozen/jlp-hedge-bot@sha256:95568a7edbe42ee390b5cdc27688ae3fc52cbf45f14f85db2cdbf4be625c3093 "
        "737b99e6b1ebab03914b4af45c199ca49fdc2b4e 53271929482/1"
    )
    bind_quota_release(docs, pod, cfg, release)
    return docs, pod, cfg, release


def with_proof_quota(docs, pod, *, prepare=False):
    docs.append(quota_manifest())
    dep = next(d for d in docs if d["kind"] == "Deployment")
    dep["metadata"]["annotations"] = {
        HOST + "/proof-quota": "prepare" if prepare else "verified-sha256:" + "7a" * 32,
    }
    if not prepare:
        pod["containers"][0]["env"].append(deepcopy(QUOTA_ENV))


def test_proof_quota_requires_separate_live_approvals():
    docs, pod, _, release = approved_quota_profile()
    identity = approved_identity()
    initial = deepcopy(docs)
    with_proof_quota(docs, pod, prepare=True)
    staged = deepcopy(docs)
    dep = next(d for d in docs if d["kind"] == "Deployment")
    assert dep["spec"] == next(d for d in initial if d["kind"] == "Deployment")["spec"]
    docs.pop()
    with_proof_quota(docs, pod)
    profiles = [initial, staged, docs]
    receipts = [live_approval(profile, release, identity) for profile in profiles]
    assert len(set(receipts)) == 3
    for i, profile in enumerate(profiles):
        for j, receipt in enumerate(receipts):
            if i == j:
                check_paper(profile, release, receipt, identity)
            else:
                with pytest.raises(ValueError, match="separate LIVE"):
                    check_paper(profile, release, receipt, identity)


@pytest.mark.parametrize("change", ["missing", "no_source", "env_in_prepare", "old_receipt",
                                    "unknown", "bare", "numeric", "unrelated", "empty", "no_ref"])
def test_quota_target_receipt_is_required(change):
    docs, pod, _, release = approved_quota_profile()
    identity = approved_identity()
    with_proof_quota(docs, pod)
    receipt = live_approval(docs, release, identity)
    dep = next(d for d in docs if d["kind"] == "Deployment")
    annotations = dep["metadata"]["annotations"]
    field = HOST + "/proof-quota"
    if change == "missing":
        dep["metadata"].pop("annotations")
    elif change == "no_source":
        docs.pop()
        pod["containers"][0]["env"].pop()
    elif change == "env_in_prepare":
        annotations[field] = "prepare"
    elif change == "old_receipt":
        annotations[field] = "verified-sha256:" + "8b" * 32
    elif change == "unknown":
        annotations[field] = "verified"
    elif change == "bare":
        annotations[field] = "verified-sha256:"
    elif change == "numeric":
        annotations[field] = 1
    elif change == "unrelated":
        annotations["argocd.argoproj.io/hook"] = "PreSync"
    elif change == "empty":
        annotations[field] = ""
    elif change == "no_ref":
        pod["containers"][0]["env"].pop()
    else:
        raise AssertionError(change)
    if change != "old_receipt":
        receipt = live_approval(docs, release, identity)
    with pytest.raises(ValueError):
        check_paper(docs, release, receipt, identity)


@pytest.mark.parametrize("profile", ["dormant", "paper", "activation_paper", "activation_live"])
def test_proof_quota_excluded_from_all_other_profiles(profile):
    identity = approved_identity()
    if profile == "dormant":
        docs, _, pod, _ = rendered_paper()
        release = ""
    else:
        docs, pod, _, release = pacifica_docs(live=profile == "activation_live", activation=profile.startswith("activation"))
    check_paper(docs, release, live_approval(docs, release, identity), identity)
    with_proof_quota(docs, pod)
    with pytest.raises(ValueError, match="regular Pacifica LIVE"):
        check_paper(docs, release, live_approval(docs, release, identity), identity)


@pytest.mark.parametrize("change", [
    "missing_ref", "missing_source", "duplicate_env", "duplicate_source", "plaintext", "optional",
    "wrong_source", "wrong_key", "rename", "init", "env_from", "config", "mutable", "numeric_bool",
    "refresh", "remote", "second_field", "template", "target", "store", "annotation", "label", "wave",
])
def test_proof_quota_rejects_modified_projection(change):
    docs, pod, cfg, release = approved_quota_profile()
    with_proof_quota(docs, pod)
    bot = pod["containers"][0]
    env = bot["env"][-1]
    ref = env["valueFrom"]["secretKeyRef"]
    source = docs[-1]
    spec = source["spec"]
    target = spec["target"]
    metadata = source["metadata"]
    if change == "missing_ref":
        bot["env"].pop()
    elif change == "missing_source":
        docs.pop()
    elif change == "duplicate_env":
        bot["env"].append(deepcopy(env))
    elif change == "duplicate_source":
        docs.append(deepcopy(source))
    elif change == "plaintext":
        env.pop("valueFrom")
        env["value"] = "invalid"
    elif change == "optional":
        ref["optional"] = True
    elif change == "wrong_source":
        ref["name"] = SIGNER
    elif change == "wrong_key":
        ref["key"] = TG_TOKEN
    elif change == "rename":
        env["name"] = "PACIFICA_OTHER"
    elif change == "init":
        pod["initContainers"][0]["env"] = [deepcopy(env)]
    elif change == "env_from":
        bot["envFrom"].append({"secretRef": {"name": QUOTA}})
    elif change == "config":
        cfg[QUOTA_KEY] = "invalid"
    elif change == "mutable":
        target["immutable"] = False
    elif change == "numeric_bool":
        target["immutable"] = 1
    elif change == "refresh":
        spec["refreshPolicy"] = "Periodic"
    elif change == "remote":
        spec["data"][0]["remoteRef"]["key"] = "OTHER"
    elif change == "second_field":
        spec["data"].append(deepcopy(spec["data"][0]))
    elif change == "template":
        target["template"]["data"][QUOTA_KEY] = "{{ .quota }}"
    elif change == "target":
        target["name"] = SIGNER
    elif change == "store":
        spec["secretStoreRef"]["name"] = "other"
    elif change == "annotation":
        metadata["annotations"]["argocd.argoproj.io/hook"] = "PreSync"
    elif change == "label":
        metadata["labels"] = {"copy": "other"}
    elif change == "wave":
        metadata["annotations"]["argocd.argoproj.io/sync-wave"] = "0"
    else:
        raise AssertionError(change)
    identity = approved_identity()
    with pytest.raises(ValueError):
        check_paper(docs, release, live_approval(docs, release, identity), identity)

@pytest.mark.parametrize("annotation,value", [
    ("argocd.argoproj.io/sync-wave", "-2"),
    ("argocd.argoproj.io/hook", "PreSync"),
    ("argocd.argoproj.io/sync-options", "Force=true,Replace=true"),
    ("helm.sh/hook", "pre-install"),
])
def test_proof_quota_requires_normal_deployment_wave(annotation, value):
    docs, pod, _, release = approved_quota_profile()
    with_proof_quota(docs, pod)
    dep = next(d for d in docs if d["kind"] == "Deployment")
    dep["metadata"]["annotations"] = {annotation: value}
    identity = approved_identity()
    with pytest.raises(ValueError, match="normal Deployment wave"):
        check_paper(docs, release, live_approval(docs, release, identity), identity)


@pytest.mark.parametrize("change", ["previous", "digest", "revision", "build"])
def test_proof_quota_requires_compatible_release(change):
    docs, pod, cfg, release = approved_quota_profile()
    earlier = (
        "ghcr.io/web3-frozen/jlp-hedge-bot@sha256:ecee536f0e9932be5a11394bbd4b809871b8dc82870e827da15d6c9704e3e40d "
        "0ebc7e2b1dd56955237e0f724128bc7fffc31454 53087815750/1"
    )
    if change == "previous":
        release = earlier
    else:
        pos = ["digest", "revision", "build"].index(change)
        release = release.replace(release.split()[pos], earlier.split()[pos])
    bind_quota_release(docs, pod, cfg, release)
    identity = approved_identity()
    check_paper(docs, release, live_approval(docs, release, identity), identity)
    with_proof_quota(docs, pod)
    with pytest.raises(ValueError, match="compatible proof quota release"):
        check_paper(docs, release, live_approval(docs, release, identity), identity)
