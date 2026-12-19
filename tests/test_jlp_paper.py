"""Safety properties for the JLP PAPER profile. Also checked on CI renders."""
from pathlib import Path

import yaml
import pytest
from check_jlp_paper import check_auth, check_paper, check_route, RETIRED


ROOT = Path(__file__).resolve().parents[1]
JLP = ROOT / "workloads/jlp-hedge-bot"
AUTH = ROOT / "platform/authentik"


def load(f):
    return yaml.safe_load(f.read_text())


def test_paper_cannot_sync_or_mount_trading_material():
    resources = load(JLP / "kustomization.yaml")["resources"]
    assert "keystore-external-secret.yaml" not in resources
    dep = load(JLP / "deployment.yaml")
    pod = dep["spec"]["template"]["spec"]
    replicas = dep["spec"]["replicas"]
    image, = load(JLP / "kustomization.yaml")["images"]
    assert replicas in (0, 1)
    if image["digest"] == RETIRED:
        assert replicas == 0
    assert {v["name"] for v in pod["volumes"]} == {"state", "tmp"}
    bot, = pod["containers"]
    refs = {e["name"]: e["valueFrom"] for e in bot["env"]}
    for name in ("SOLANA_WALLET_ADDRESS", "HL_MASTER_ADDRESS"):
        assert refs[name]["secretKeyRef"] == {"name": "jlp-watch-addresses", "key": name}
    assert all("secretRef" not in source for source in bot["envFrom"])
    cfg = dict(
        row.split("=", 1) for row in (JLP / "paper.env").read_text().splitlines()
        if row and not row.startswith("#")
    )
    for key in ["LIVE_ENABLED", "AUTO_OPEN", "AUTO_LOOP_REBALANCE"]:
        assert cfg[key] == "false"
    assert cfg["ADMIN_CONTROL_ENABLED"] == ("true" if replicas else "false")
    assert cfg["ADMIN_OPERATOR_USERNAME"] == "akadmin"
    assert not any(key.endswith("_FILE") for key in cfg)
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
    docs = [load(JLP / name) for name in profile["resources"] if name != "ingress.yaml"]
    name = "jlp-hedge-bot-config-1234567890"
    values = dict(
        row.split("=", 1) for row in (JLP / "paper.env").read_text().splitlines()
        if row and not row.startswith("#")
    )
    docs.append({"kind": "ConfigMap", "metadata": {"name": name}, "data": values, "immutable": True})
    for row in docs:
        if row["kind"] != "Namespace":
            row["metadata"]["namespace"] = profile["namespace"]
    spec = next(row for row in docs if row["kind"] == "Deployment")["spec"]
    pod = spec["template"]["spec"]
    spec["replicas"] = 0
    values["ADMIN_CONTROL_ENABLED"] = "false"
    for c in pod["containers"] + pod["initContainers"]:
        c["image"] += "@" + RETIRED
    pod["containers"][0]["envFrom"][0]["configMapRef"]["name"] = name
    return docs, spec, pod, values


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
        refs[1]["remoteRef"]["property"] = "ciphertext"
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
