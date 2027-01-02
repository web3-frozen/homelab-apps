"""Validate the isolated JLP process and its explicit PAPER or LIVE authorization."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import os
import re
import sys

import yaml


RETIRED = "sha256:68ea0979823ee570d76bba1e8d962faf1d39012e41a15d28220d0cfc11916476"
# Keep paused manifests valid during a protected policy transition, but
# refuse every pre-pair Pacifica image even with an old release receipt.
RETIRED_IMAGES = (
    RETIRED,
    "sha256:7fbe5215d84cabf8c8d62d32a2f566db8b43c286fd6750e8c76678b3e58ed140",  # Pacifica .1
    "sha256:b9bf6790cb0df9124e8f9a77093026907a0299e05613b7fb8f17ed8ad8c2d0a5",  # Pacifica .2
    "sha256:0aaed7cbc43b96802c6b743a7265261f2a854a4cfc93a07d7d9dc59bee058e15",  # Pacifica .3
    "sha256:43018ed8689023b3b51f13215be8b0a552f19ef850dd9f952c58a2b624e5f299",  # Pacifica .4
    "sha256:f094b901820ba7a9799ad073fa7d1484a410350e17787551f2836d92d6700d03",  # Pacifica .5
    "sha256:955151310774b2edb4c62e3515247d75c0ae0f45795cf44b8d6f0db3d493352c",  # Pacifica .6
    "sha256:b467e2cdfb235831939e49a74de424385c1c7389eca099eb7e051c1537c72d47",  # Pacifica .7
)
APP = "jlp-hedge-bot"
HOST = "jlp.dummysui.monster"
CLIENT = "221.124.77.37"
RULE = f"Host(`{HOST}`) && Header(`X-Forwarded-Proto`, `https`) && Header(`CF-Connecting-IP`, `{CLIENT}`)"
IP_POLICY = {"ipAllowList": {"sourceRange": [CLIENT + "/32"], "ipStrategy": {"depth": 1}}}
WATCH = "jlp-watch-addresses"
HISTORY = "jlp-pacifica-history-rpc-a788fd658006205395ca40ab16a169a8"
FALLBACK = "SOLANA_RPC_FALLBACK_URL"
OWNER = {"kind": "ClusterSecretStore", "name": "infisical"}
HISTORY_SPEC = {
    "refreshPolicy": "CreatedOnce", "secretStoreRef": OWNER,
    "target": {
        "name": HISTORY, "creationPolicy": "Owner", "deletionPolicy": "Retain", "immutable": True,
        "template": {"type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace",
                     "data": {FALLBACK: (
                         '{{ if mustRegexMatch "^[A-Za-z0-9_-]{16,128}$" .rpc }}'
                         'https://mainnet.helius-rpc.com/?api-key={{ .rpc }}'
                         '{{ else }}{{ .INVALID_HELIUS_KEY }}{{ end }}'
                     )}},
    },
    "data": [{"secretKey": "rpc", "remoteRef": {"key": "JLP_HELIUS_API_KEY"}}],
}
HISTORY_ENV = {"name": FALLBACK, "valueFrom": {"secretKeyRef": {"name": HISTORY, "key": FALLBACK}}}
ALCHEMY = "jlp-pacifica-alchemy-rpc-05ee600197cd49e6b81e61c16628ed53"
PRIMARY = "SOLANA_RPC_URL"
PAIR = "PLAN_B_RPC_PAIR"
ALCHEMY_SPEC = {
    "refreshPolicy": "CreatedOnce", "secretStoreRef": OWNER,
    "target": {
        "name": ALCHEMY, "creationPolicy": "Owner", "deletionPolicy": "Retain", "immutable": True,
        "template": {"type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace",
                     "data": {PRIMARY: (
                         '{{ if mustRegexMatch "^[A-Za-z0-9_-]{16,128}$" .rpc }}'
                         'https://solana-mainnet.g.alchemy.com/v2/{{ .rpc }}'
                         '{{ else }}{{ .INVALID_ALCHEMY_KEY }}{{ end }}'
                     )}},
    },
    "data": [{"secretKey": "rpc", "remoteRef": {"key": "JLP_ALCHEMY_API_KEY"}}],
}
ALCHEMY_ENV = {"name": PRIMARY, "valueFrom": {"secretKeyRef": {"name": ALCHEMY, "key": PRIMARY}}}
ALCHEMY_SECOND = "jlp-pacifica-alchemy-rpc-second-0f0aa8ee604883618b3d6f87c06cf1c9"
SECOND = "JLP_ALCHEMY_API_KEY_SECOND"
ALCHEMY_SECOND_SPEC = {
    "refreshPolicy": "CreatedOnce", "secretStoreRef": OWNER,
    "target": {
        "name": ALCHEMY_SECOND, "creationPolicy": "Owner", "deletionPolicy": "Retain", "immutable": True,
        "template": {"type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace",
                     "data": {SECOND: (
                         '{{ if .rpc }}{{ if or (eq (trim .rpc) "") (eq (lower (trim .rpc)) "null") }}'
                         '{{ else if mustRegexMatch "^[A-Za-z0-9_-]{16,128}$" .rpc }}{{ .rpc }}'
                         '{{ else }}{{ .INVALID_ALCHEMY_KEY_SECOND }}{{ end }}{{ end }}'
                     )}},
    },
    "data": [{"secretKey": "rpc", "remoteRef": {"key": SECOND}}],
}
ALCHEMY_SECOND_ENV = {"name": SECOND, "valueFrom": {"secretKeyRef": {"name": ALCHEMY_SECOND, "key": SECOND, "optional": True}}}
TELEGRAM = "jlp-pacifica-telegram-8db7fa62ca750ce6f0d735fc79896263"
TG_TOKEN = "TELEGRAM_BOT_TOKEN"
TG_CHAT = "TELEGRAM_CHAT_ID"
TELEGRAM_SPEC = {
    "refreshPolicy": "CreatedOnce", "secretStoreRef": OWNER,
    "target": {
        "name": TELEGRAM, "creationPolicy": "Owner", "deletionPolicy": "Retain", "immutable": True,
        "template": {"type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace",
                     "data": {
                         TG_TOKEN: (
                             '{{ $t := trim .token }}'
                             '{{ if mustRegexMatch "^[0-9]{6,16}:[A-Za-z0-9_-]{20,128}$" $t }}{{ $t }}'
                             '{{ else }}{{ .INVALID_TELEGRAM_BOT_TOKEN }}{{ end }}'
                         ),
                         TG_CHAT: (
                             '{{ $c := trim .chat }}'
                             '{{ if mustRegexMatch "^-?[0-9]{1,20}$" $c }}{{ $c }}'
                             '{{ else }}{{ .INVALID_TELEGRAM_CHAT_ID }}{{ end }}'
                         ),
                     }},
    },
    "data": [
        {"secretKey": "token", "remoteRef": {"key": "INFRA_TELEGRAM_BOT_TOKEN"}},
        {"secretKey": "chat", "remoteRef": {"key": "INFRA_TELEGRAM_BOT_CHAT_ID"}},
    ],
}
TELEGRAM_TOKEN_ENV = {"name": TG_TOKEN, "valueFrom": {"secretKeyRef": {"name": TELEGRAM, "key": TG_TOKEN}}}
TELEGRAM_CHAT_ENV = {"name": TG_CHAT, "valueFrom": {"secretKeyRef": {"name": TELEGRAM, "key": TG_CHAT}}}
QUOTA = "jlp-pacifica-quota-862c41311b67a6e67f07b039c83f1372"
# An ordinary LIVE receipt alone cannot establish that an image accepts
# or confines the quota key. Re-review this tuple at policy installation.
QUOTA_RELEASE = (
    "ghcr.io/web3-frozen/jlp-hedge-bot@sha256:c3d0e22897c51b9af46a3cf7ca05bd2c9d10c7cb801ba21b7041fe95e93299b6 "
    "787cd13d14103e99ae98446fae46ecaae0ab8d33 53254153592/1"
)
QUOTA_KEY = "PACIFICA_API_CONFIG_KEY"
QUOTA_ENV = {"name": QUOTA_KEY, "valueFrom": {"secretKeyRef": {"name": QUOTA, "key": QUOTA_KEY}}}
PAPER_FIELDS = frozenset("""
    LIVE_ENABLED HL_ALLOW_MASTER_KEY SOLANA_RPC_URL SOLANA_RPC_FALLBACK_URL
    TARGET_LEVERAGE MIN_LEVERAGE MAX_LEVERAGE EMERGENCY_LTV_PCT WARN_LTV_PCT
    TARGET_HL_LEVERAGE WARN_HL_LEVERAGE MAX_HL_LEVERAGE WARN_HL_LIQ_DIST_PCT
    MIN_HL_LIQ_DIST_PCT DELTA_DRIFT_PCT MIN_REBALANCE_USD DELTA_MODE MAX_BORROW_APR_PCT
    AUTO_OPEN AUTO_LOOP_REBALANCE MAX_DAILY_TRADES MAX_DAILY_TURNOVER_USD
    MAX_SINGLE_TRADE_USD MIN_ACTION_COOLDOWN_SEC STATE_DIR BIND_HOST ADMIN_CONTROL_ENABLED
    HTTP_PORT ADMIN_PORT ADMIN_ALLOWED_ORIGIN ADMIN_REQUIRE_AUTH ADMIN_OPERATOR_USERNAME ADMIN_CLIENT_IP POLL_INTERVAL_SEC
    DAILY_DIGEST_HOUR_HKT
""".split())


def require(condition, message):
    if not condition:
        raise ValueError(f"JLP PAPER rejected — {message}")


def one(items, kind):
    found = [i for i in items if i["kind"] == kind]
    require(len(found) == 1, f"expected one {kind}")
    return found[0]


SIGNER = "jlp-pacifica-signer-50812b4035fa1da86d1bea8a02257d48"
SIGNER_DIR = "/run/secrets/jlp-pacifica"
SIGNER_MOUNT = {"name": "solana-signer", "mountPath": SIGNER_DIR, "readOnly": True}
SIGNER_VOLUME = {"name": "solana-signer", "secret": {
    "secretName": SIGNER, "defaultMode": 0o440, "items": [
        {"key": "solana-keystore.json", "path": "solana-keystore.json"},
        {"key": "solana-passphrase", "path": "solana-passphrase"}]}}
SIGNER_SPEC = {
    "refreshPolicy": "CreatedOnce",
    "secretStoreRef": OWNER,
    "target": {"name": SIGNER, "creationPolicy": "Owner", "deletionPolicy": "Retain"},
    "data": [
        {"secretKey": "solana-keystore.json", "remoteRef": {"key": "JLP_SOLANA_KEYSTORE_JSON"}},
        {"secretKey": "solana-passphrase", "remoteRef": {"key": "JLP_SOLANA_KEYSTORE_PASSPHRASE"}},
    ],
}
SIGNER_FIELDS = {
    "SOLANA_KEYSTORE_FILE": SIGNER_DIR + "/solana-keystore.json",
    "SOLANA_PASSPHRASE_FILE": SIGNER_DIR + "/solana-passphrase",
    "PACIFICA_ALLOW_OWNER_SIGNING": "true",
}
SIGNER_PATH_FIELDS = {
    key: value for key, value in SIGNER_FIELDS.items()
    if key != "PACIFICA_ALLOW_OWNER_SIGNING"
}
ACTIVATION_FIELD = "PACIFICA_ACTIVATION_ONLY"
PREFUNDED_FIELD = "PACIFICA_PREFUNDED_USDC"

# In the reviewed release, activation selects a deposit-only runner. There
# is no trading executor, settings are locked, and the signer rejects any
# vault intent. The 18% ceiling only checks the observed rate for a later
# rollout. Zero is not a supported APR setting and cannot disable borrowing.
# Keep the separate execution budget at the parser minima. Only the exact
# 10 USDC deposit is authorized by the runner, even below those ceilings.
ACTIVATION_POLICY = {
    ACTIVATION_FIELD: "true", PREFUNDED_FIELD: "10",
    "AUTO_OPEN": "false", "AUTO_LOOP_REBALANCE": "false",
    "MAX_BORROW_APR_PCT": "18",
    "MAX_DAILY_TRADES": "1", "MAX_SINGLE_TRADE_USD": "20",
    "MAX_DAILY_TURNOVER_USD": "100",
}
PLAN_B = {
    "HEDGE_VENUE": "pacifica", "EXECUTION_CAPITAL_USD": "1000",
    "PLAN_B_DEPLOYMENT": "true", "PLAN_B_PUBLIC_HISTORY": "true",
    "PACIFICA_PREFUNDED_USDC": "0", "COMPARE_JLP_ROUTES": "true",
    "TARGET_LEVERAGE": "1.6", "MIN_LEVERAGE": "1.45", "MAX_LEVERAGE": "1.95",
    "MAX_SINGLE_TRADE_USD": "2000", "MAX_DAILY_TURNOVER_USD": "10000",
    "MAX_DAILY_TRADES": "24", "MIN_ACTION_COOLDOWN_SEC": "90",
    "WARN_LTV_PCT": "55", "EMERGENCY_LTV_PCT": "65", "MAX_BORROW_APR_PCT": "18",
    "TARGET_HL_LEVERAGE": "2.2", "WARN_HL_LEVERAGE": "2.7", "MAX_HL_LEVERAGE": "3.5",
    "WARN_HL_LIQ_DIST_PCT": "32", "MIN_HL_LIQ_DIST_PCT": "22",
    "DELTA_DRIFT_PCT": "4", "MIN_REBALANCE_USD": "15", "DELTA_MODE": "neutral-28d",
    "POLL_INTERVAL_SEC": "30", "DAILY_DIGEST_HOUR_HKT": "9",
    "AUTO_LOOP_REBALANCE": "false",
}


def live_approval(items, release, auth_scope):
    # A PAPER approval never authorizes signer access. Pin every rendered
    # workload field as well as the verified private release tuple. Sorting
    # object keys preserves the distinction between YAML bool and int.
    require(auth_scope and len(auth_scope) == 8 and isinstance(auth_scope[7], list) and
            len(auth_scope[7]) == 1 and
            auth_scope[7][0]["metadata"]["name"] == "authentik-config" and
            auth_scope[7][0]["metadata"]["namespace"] == "authentik",
            "separate LIVE identity scope required")
    rendered = json.dumps([items, auth_scope], sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return f"{release} sha256:{hashlib.sha256(rendered.encode()).hexdigest()}"


def check_paper(items, approved_release="", approved_live="", auth_scope=None):
    cm = one(items, "ConfigMap")
    cfg = cm["data"]
    pacifica = cfg.get("HEDGE_VENUE") == "pacifica"
    live = cfg.get("LIVE_ENABLED") == "true"
    if pacifica and ACTIVATION_FIELD in cfg:
        require(cfg[ACTIVATION_FIELD] == "true", "activation flag must be exactly true")
    activation = pacifica and cfg.get(ACTIVATION_FIELD) == "true"
    approved = Counter([
        "Namespace", "Deployment", "ConfigMap", "Service", "PersistentVolumeClaim",
        "ExternalSecret", "ExternalSecret", "NetworkPolicy", "ServiceMonitor", "PrometheusRule",
    ])
    replicas = one(items, "Deployment")["spec"]["replicas"]
    active = type(replicas) is int and replicas == 1
    history = pacifica and active
    if history:
        approved.update(["ExternalSecret", "ExternalSecret", "ExternalSecret", "ExternalSecret"])
    quota = any(i["kind"] == "ExternalSecret" and i["metadata"]["name"] == QUOTA for i in items)
    if quota:
        require(history and live and not activation and cfg.get("PACIFICA_ALLOW_OWNER_SIGNING") == "true",
                "proof quota requires regular Pacifica LIVE")
        approved.update(["ExternalSecret"])
    if activation:
        require(active, "activation requires one active Pacifica replica")
    if live:
        require(pacifica and active, "live requires one Pacifica keeper")
        approved.update(["ExternalSecret"])
    if active:
        approved.update(["IngressRoute", "Middleware", "Middleware", "Middleware"])
    # Check provenance before accepting any new workload or ingress.
    unexpected = Counter(i["kind"] for i in items) != approved
    require(one(items, "Namespace")["metadata"]["name"] == APP and
            all(i.get("metadata", {}).get("namespace") == APP for i in items if i["kind"] != "Namespace"),
            "resource outside the isolated namespace")
    deployment = one(items, "Deployment")
    require(deployment["metadata"]["name"] == APP, "wrong deployment")
    # Auto-sync must be able to create and check the new target without
    # restarting the keeper. The second LIVE approval binds the operator's
    # independent target receipt. CI cannot observe cluster owner UIDs.
    quota_control = HOST + "/proof-quota"
    meta = deployment["metadata"]
    annotations = meta.get("annotations", {})
    use_quota = False
    if quota:
        require(set(meta) == {"name", "namespace", "labels", "annotations"}
                and isinstance(annotations, dict) and set(annotations) == {quota_control},
                "proof quota requires normal Deployment wave")
        receipt = annotations[quota_control]
        use_quota = receipt != "prepare"
        if use_quota:
            require(isinstance(receipt, str) and re.fullmatch("verified-sha256:[0-9a-f]{64}", receipt),
                    "independent quota target receipt required")
    else:
        require(not isinstance(annotations, dict) or quota_control not in annotations, "missing proof quota source")
    spec = deployment["spec"]
    require(spec["strategy"]["type"] == "Recreate" and type(spec["replicas"]) is int and spec["replicas"] in (0, 1), "multiple writers")
    pod = spec["template"]["spec"]
    require(pod["automountServiceAccountToken"] is False and pod["enableServiceLinks"] is False,
            "service account token or injected environment")
    require(set(pod) == {
        "automountServiceAccountToken", "enableServiceLinks", "terminationGracePeriodSeconds",
        "securityContext", "containers", "initContainers", "imagePullSecrets", "volumes",
    } and pod["imagePullSecrets"] == [{"name": "ghcr-pull-secret"}], "pod isolation")
    annotations = spec["template"]["metadata"].get("annotations", {})
    require(annotations.get("linkerd.io/inject") == "disabled" and
            set(annotations) <= {"linkerd.io/inject", "jlp.dummysui.monster/revision",
                                 "jlp.dummysui.monster/build"}, "unexpected pod annotations")
    security = pod["securityContext"]
    require(security == {
        "runAsNonRoot": True, "runAsUser": 10001, "runAsGroup": 10001,
        "fsGroup": 10001, "fsGroupChangePolicy": "OnRootMismatch",
        "seccompProfile": {"type": "RuntimeDefault"},
    }, "pod security context")
    common = {"name", "image", "imagePullPolicy", "command", "args",
              "securityContext", "resources", "volumeMounts"}
    for container in pod["containers"] + pod["initContainers"]:
        require(container["securityContext"] == {
            "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        } and container.get("imagePullPolicy") == "IfNotPresent", "container hardening")
    require(len(pod["containers"]) == len(pod["initContainers"]) == 1, "unexpected container")
    bot, init = pod["containers"][0], pod["initContainers"][0]
    # No extra probes, restart policies, working directories or lifecycle
    # hooks may supersede the tested entrypoints and probe schedule.
    require(set(init) == common and init.get("name") == "init-state-dir"
            and set(bot) == common | {"ports", "env", "envFrom", "livenessProbe", "readinessProbe"}
            and bot.get("name") == APP, "container startup policy")
    image = bot["image"]
    require(init["image"] == image and re.fullmatch(
        "ghcr.io/web3-frozen/jlp-hedge-bot@sha256:[a-f0-9]{64}", image
    ), "unverified or inconsistent image name")
    # Receipt of human review is a repository variable outside this change.
    # The source CI emits the candidate tuple after verifying the private image.
    if spec["replicas"]:
        require(not image.endswith(RETIRED_IMAGES), "unaccepted image")
        revision = annotations.get("jlp.dummysui.monster/revision")
        run = annotations.get("jlp.dummysui.monster/build")
        require(isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision)
                and isinstance(run, str) and re.fullmatch("[1-9][0-9]*/[1-9][0-9]*", run)
                and approved_release == f"{image} {revision} {run}", "unapproved release")
        if quota:
            require(approved_release == QUOTA_RELEASE, "incompatible proof quota release")
        if live:
            require(approved_live == live_approval(items, approved_release, auth_scope),
                    "separate LIVE manifest approval required")
    require(not unexpected, "unexpected resources")
    if active:
        check_route([i for i in items if i["kind"] in {"IngressRoute", "Middleware"}])
    require(bot.get("command") == ["node"] and bot.get("args") == ["dist/cli.js", "daemon"],
            "unexpected command")
    require(pod.get("terminationGracePeriodSeconds") == 100 and bot.get("ports") == [
        {"name": "http", "containerPort": 8080, "protocol": "TCP"},
        {"name": "admin", "containerPort": 8081, "protocol": "TCP"},
    ], "invalid listeners or shutdown grace")
    for probe, path, delay, period in [
        ("livenessProbe", "/healthz", 20, 30), ("readinessProbe", "/monitorz", 10, 15),
    ]:
        require(bot.get(probe) == {
            "httpGet": {"path": path, "port": "http"},
            "initialDelaySeconds": delay, "periodSeconds": period,
            "timeoutSeconds": 5, "failureThreshold": 3,
        }, "invalid " + probe)
    require(init.get("command") == ["node"]
            and init.get("args") == ["dist/cli.js", "init-state-volume" if pacifica else "init-paper-volume"],
            "init environment or command")
    mount = {"name": "state", "mountPath": "/var/lib/jlp-hedge-bot"}
    claim = one(items, "PersistentVolumeClaim")
    require(claim["metadata"]["name"] == APP + "-state"
            and claim["metadata"].get("annotations") == {"argocd.argoproj.io/sync-options": "Prune=false,Delete=false"}
            and "ownerReferences" not in claim["metadata"]
            and claim["spec"] == {
                "accessModes": ["ReadWriteOnce"],
                "storageClassName": "longhorn",
                "resources": {"requests": {"storage": "1Gi"}},
            }
            and init.get("volumeMounts") == [mount]
            and bot.get("volumeMounts") == [mount, {"name": "tmp", "mountPath": "/tmp"}]
                + ([SIGNER_MOUNT] if live else [])
            and pod["volumes"] == [
                {"name": "state", "persistentVolumeClaim": {"claimName": APP + "-state"}},
                {"name": "tmp", "emptyDir": {"sizeLimit": "32Mi"}},
            ] + ([SIGNER_VOLUME] if live else []), "unexpected state volume or mount")
    check_secrets(items, pacifica, live, history, quota)
    name = cm["metadata"]["name"]
    require(cm.get("immutable") and re.fullmatch(APP + r"-config-[a-z0-9]{10}", name), "mutable settings")
    require(bot["envFrom"] == [{"configMapRef": {"name": name}}], "unsafe environment inheritance")
    if pacifica:
        if activation:
            require("PACIFICA_ALLOW_OWNER_SIGNING" not in cfg,
                    "activation cannot authorize owner signing")
        pinned = {key: value for key, value in PLAN_B.items() if key != PREFUNDED_FIELD}
        pinned.update({
            "PLAN_B_IMAGE_DIGEST": image.rsplit("@", 1)[1],
            "AUTO_OPEN": "true" if active else "false",
            "LIVE_ENABLED": "true" if live else "false",
        })
        if history:
            pinned[PAIR] = "alchemy-helius"
        if activation:
            pinned.update(ACTIVATION_POLICY)
        if live:
            pinned.update(SIGNER_PATH_FIELDS if activation else SIGNER_FIELDS)
        require(all(cfg.get(key) == value for key, value in pinned.items()),
                "Plan B capital or runtime settings")
        prefunded = cfg.get(PREFUNDED_FIELD)
        if activation:
            require(prefunded == "10", "activation requires ten USDC prefund")
        elif active:
            # This dedicated account trades only after the reconciled first deposit.
            require(prefunded == "10", "active Pacifica requires ten USDC prefund")
        else:
            require(prefunded == "0", "dormant Pacifica requires zero prefund")
        expected = (set(PAPER_FIELDS - {"HL_ALLOW_MASTER_KEY"}) | set(pinned)
                    | {PREFUNDED_FIELD})
        if activation:
            expected.add(ACTIVATION_FIELD)
        if history:
            expected.remove(FALLBACK)
            expected.remove(PRIMARY)
        require(set(cfg) == expected, "unknown Plan B settings")
    else:
        require(set(cfg) == PAPER_FIELDS, "unapproved or missing settings")
        for field in ("HL_ALLOW_MASTER_KEY", "LIVE_ENABLED", "AUTO_OPEN", "AUTO_LOOP_REBALANCE"):
            require(cfg[field] == "false", field)
    require(cfg["ADMIN_CONTROL_ENABLED"] == ("true" if active else "false") and
            cfg["ADMIN_OPERATOR_USERNAME"] == "akadmin" and cfg["ADMIN_CLIENT_IP"] == CLIENT and
            cfg["ADMIN_ALLOWED_ORIGIN"] == "https://" + HOST, "operator scope")
    require(cfg["BIND_HOST"] == "0.0.0.0" and cfg["ADMIN_REQUIRE_AUTH"] == "true"
            and cfg["HTTP_PORT"] == "8080" and cfg["ADMIN_PORT"] == "8081", "probe or auth configuration")
    require(cfg["STATE_DIR"] == mount["mountPath"] + "/state", "incorrect state directory")
    if not history:
        require(cfg[PRIMARY] == "https://api.mainnet-beta.solana.com" and
                cfg[FALLBACK] == "https://solana-rpc.publicnode.com", "unexpected public RPC")
    require(0 < float(cfg["MAX_SINGLE_TRADE_USD"]) <= 10000 and
            0 < float(cfg["MAX_DAILY_TURNOVER_USD"]) <= 20000 and
            0 < int(cfg["MAX_DAILY_TRADES"]) <= 24, "budget exceeds PAPER envelope")
    require(bot["env"] == [
        {"name": key, "valueFrom": {"secretKeyRef": {"name": WATCH, "key": key}}}
        for key in (("SOLANA_WALLET_ADDRESS",) if pacifica else ("SOLANA_WALLET_ADDRESS", "HL_MASTER_ADDRESS"))
    ] + ([HISTORY_ENV, ALCHEMY_ENV, ALCHEMY_SECOND_ENV, TELEGRAM_TOKEN_ENV, TELEGRAM_CHAT_ENV] if history else [])
        + ([QUOTA_ENV] if use_quota else []),
        "watch address, history RPC, Telegram or proof quota projection")
    svc = one(items, "Service")["spec"]
    require(svc["type"] == "ClusterIP" and svc.get("publishNotReadyAddresses") is True, "metrics unavailable")
    match = {"app": APP, "app.kubernetes.io/name": APP}
    labels = spec["template"]["metadata"]["labels"]
    require(spec["selector"]["matchLabels"] == match and svc["selector"] == match
            and all(labels.get(k) == v for k, v in match.items())
            and svc["ports"] == [
                {"name": "http", "port": 8080, "protocol": "TCP", "targetPort": "http"},
                {"name": "admin", "port": 8081, "protocol": "TCP", "targetPort": "admin"},
            ], "service isolation")
    require(one(items, "Service")["metadata"]["labels"]["app"] == APP
            and one(items, "ServiceMonitor")["spec"] == {
                "selector": {"matchLabels": {"app": APP}},
                "endpoints": [{"port": "http", "path": "/metrics", "interval": "30s", "scrapeTimeout": "10s"}],
            }, "metrics endpoint")
    net = one(items, "NetworkPolicy")["spec"]
    require(net["podSelector"] == {"matchLabels": {"app.kubernetes.io/name": APP}},
            "unmatched network policy")
    require(set(net["policyTypes"]) == {"Ingress", "Egress"}, "network isolation")
    dns, external = net["egress"]
    peer, = dns["to"]
    require(peer["namespaceSelector"]["matchLabels"] == {"kubernetes.io/metadata.name": "kube-system"}
            and peer["podSelector"]["matchLabels"] == {"k8s-app": "kube-dns"} and
            dns["ports"] == [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}], "DNS access")
    block, = external["to"]
    denied = {"0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
              "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4"}
    require(external["ports"] == [{"protocol": "TCP", "port": 443}] and
            block["ipBlock"]["cidr"] == "0.0.0.0/0" and
            Counter(block["ipBlock"]["except"]) == Counter(denied), "unsafe egress")
    expected = {8080: ("monitoring", "prometheus"), 8081: ("kube-system", "traefik")}
    for rule in net["ingress"]:
        port, = rule["ports"]
        peer, = rule["from"]
        ns, app = expected.pop(port["port"])
        require(peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"] == ns and
                peer["podSelector"]["matchLabels"]["app.kubernetes.io/name"] == app and
                port["protocol"] == "TCP" and "endPort" not in port, "unsafe peer")
    require(not expected, "missing network rules")


def base58_bound(byte_count):
    """Minimum Base58 integer with byte_count + 1 nonzero-width bytes."""
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    key = ""
    value = 1 << (8 * byte_count)
    while value:
        value, digit = divmod(value, 58)
        key = alphabet[digit] + key
    return key


def solana_template():
    # The ESO v2 function set has no Base58 decoder. Each leading '1' is
    # one zero byte. Compare the remaining magnitude to the two bounding
    # powers of 256, padded so bytewise order equals numeric order.
    bounds = " ".join(f'"{base58_bound(n)}"' for n in range(33))
    return (
        '{{ $n := sub 32 (len (mustRegexFind "^1*" .sol)) }}'
        '{{ $m := printf "%44s" (mustRegexReplaceAll "^1+" .sol "") }}'
        '{{ $limits := list ' + bounds + ' }}'
        '{{ if and (mustRegexMatch "^[1-9A-HJ-NP-Za-km-z]{32,44}$" .sol) '
        '(gt $n 0) (ge $m (printf "%44s" (index $limits (sub $n 1)))) '
        '(lt $m (printf "%44s" (index $limits $n))) }}'
        '{{ .sol }}{{ else }}{{ .INVALID_PUBLIC_KEY }}{{ end }}'
    )


def quota_manifest():
    # Match the daemon's unmodified eight-character prefix and 16 decoded
    # bytes. As with solana_template, each leading '1' is one zero byte.
    bounds = " ".join(f'"{base58_bound(n)}"' for n in range(17))
    template = (
        '{{ $s := mustRegexReplaceAll "^[A-Za-z0-9]{8}_" .quota "" }}'
        '{{ $n := sub 16 (len (mustRegexFind "^1*" $s)) }}'
        '{{ $m := printf "%22s" (mustRegexReplaceAll "^1+" $s "") }}'
        '{{ $limits := list ' + bounds + ' }}'
        '{{ if and (mustRegexMatch "^[A-Za-z0-9]{8}_[1-9A-HJ-NP-Za-km-z]{16,22}$" .quota) '
        '(or (eq $s "1111111111111111") (and (gt $n 0) '
        '(ge $m (printf "%22s" (index $limits (sub $n 1)))) '
        '(lt $m (printf "%22s" (index $limits $n))))) }}'
        '{{ .quota }}{{ else }}{{ .INVALID_PACIFICA_API_CONFIG_KEY }}{{ end }}'
    )
    return {
        "apiVersion": "external-secrets.io/v1", "kind": "ExternalSecret",
        "metadata": {"name": QUOTA, "namespace": APP, "annotations": {"argocd.argoproj.io/sync-wave": "-1"}},
        "spec": {
            "refreshPolicy": "CreatedOnce", "secretStoreRef": dict(OWNER),
            "target": {
                "name": QUOTA, "creationPolicy": "Owner", "deletionPolicy": "Retain", "immutable": True,
                "template": {"type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace",
                             "data": {QUOTA_KEY: template}},
            },
            "data": [{"secretKey": "quota", "remoteRef": {"key": "JLP_PACIFICA_API_CONFIG_KEY"}}],
        },
    }


def check_secrets(items, pacifica=False, live=False, history=False, quota=False):
    sources = [i for i in items if i["kind"] == "ExternalSecret"]
    require(len(sources) == 2 + int(live) + 4 * int(history) + int(quota) and all(r["apiVersion"] == "external-secrets.io/v1" for r in sources),
            "unexpected secret provider")
    by_name = {r["metadata"]["name"]: r["spec"] for r in sources}
    if quota:
        candidates = [r for r in sources if r["metadata"]["name"] == QUOTA]
        require(json.dumps(candidates, sort_keys=True) == json.dumps([quota_manifest()], sort_keys=True),
                "dedicated immutable proof quota projection only")
    if history:
        # Match the entire projection, including the fixed origin and the
        # only allowed query parameter. Reject lookalike JSON types.
        require(json.dumps(by_name.get(HISTORY), sort_keys=True) == json.dumps(HISTORY_SPEC, sort_keys=True),
                "dedicated historical RPC only")
        require(json.dumps(by_name.get(ALCHEMY), sort_keys=True) == json.dumps(ALCHEMY_SPEC, sort_keys=True),
                "dedicated Alchemy RPC only")
        require(json.dumps(by_name.get(ALCHEMY_SECOND), sort_keys=True) == json.dumps(ALCHEMY_SECOND_SPEC, sort_keys=True),
                "dedicated secondary Alchemy RPC only")
        require(json.dumps(by_name.get(TELEGRAM), sort_keys=True) == json.dumps(TELEGRAM_SPEC, sort_keys=True),
                "dedicated Telegram notification secret only")
    if live:
        require(by_name.get(SIGNER) == SIGNER_SPEC, "Solana owner projection only")
    # A template can otherwise copy source data into arbitrary keys.
    require(by_name.get(APP + "-ghcr-pull") == {
        "secretStoreRef": OWNER,
        "target": {"name": "ghcr-pull-secret", "creationPolicy": "Owner",
                   "template": {"type": "kubernetes.io/dockerconfigjson",
                                "data": {".dockerconfigjson":
                                    '{"auths":{"ghcr.io":{"auth":"{{ printf "web3-frozen:%s" .token | b64enc }}"}}}'}}},
        "data": [{"secretKey": "token", "remoteRef": {"key": "BTC_TQQQ_GHCR_READ_TOKEN"}}],
    }, "registry pull only")
    data = {
        "SOLANA_WALLET_ADDRESS": solana_template(),
        "HL_MASTER_ADDRESS": '{{ if and (mustRegexMatch "^0x[0-9A-Fa-f]{40}$" .evm) '
                             '(ne .evm "0x0000000000000000000000000000000000000000") }}{{ .evm }}{{ else }}'
                             '{{ .INVALID_ADDRESS }}{{ end }}',
    }
    public = [{"secretKey": "sol", "remoteRef": {"key": "JLP_SOLANA_KEYSTORE_JSON", "property": "pubkey"}}]
    if pacifica:
        del data["HL_MASTER_ADDRESS"]
    else:
        public.append({"secretKey": "evm", "remoteRef": {"key": "JLP_HL_KEYSTORE_JSON", "property": "address"}})
    require(by_name.get(WATCH) == {
        "secretStoreRef": OWNER,
        "refreshInterval": "1h",
        "target": {"name": WATCH, "creationPolicy": "Owner", "template": {
            "type": "Opaque", "engineVersion": "v2", "mergePolicy": "Replace", "data": data}},
        "data": public,
    }, "only the required public watch properties may be synchronized")


def check_route(routes, callback=False, *, dormant=False):
    allow = "jlp-auth-ip-allowlist" if callback else "jlp-ip-allowlist"
    identity = ["X-authentik-username", "X-authentik-groups", "X-authentik-meta-app"]
    actual = {r["metadata"]["name"]: r["spec"] for r in routes if r["kind"] == "Middleware"}
    expected = {allow: IP_POLICY}
    strip = "jlp-auth-strip-forwarded" if callback else "jlp-strip-identity"
    fields = {k: "" for k in ["Authorization", *identity]}
    # Traefik 3.8 expands the auth request allowlist when forwarded headers
    # are trusted. Clear its entire managed set after the IP check. Rebuild
    # the public origin and let Traefik derive method and URI from the request.
    forwarded = [
        "Forwarded", "X-Forwarded-For", "X-Forwarded-Uri", "X-Forwarded-Method",
        "X-Forwarded-Prefix", "X-Forwarded-Server", "X-Forwarded-Scheme",
        "X-Forwarded-Tls-Client-Cert", "X-Forwarded-Tls-Client-Cert-Info",
        "X-Real-Ip", "X-Scheme", "X-Original-Url",
    ]
    # The base workflow checks the unmounted file even during policy installation.
    # An active render always requires the complete HTTPS policy on both routes.
    trust = actual.get("jlp-forward-auth", {}).get("forwardAuth", {}).get("trustForwardHeader")
    legacy = dormant and not callback and trust is False
    if not legacy:
        fields.update({k: "" for k in forwarded})
        fields.update({"X-Forwarded-Host": "jlp.dummysui.monster",
                       "X-Forwarded-Proto": "https", "X-Forwarded-Port": "443"})
    expected[strip] = {"headers": {"customRequestHeaders": fields}}
    if not callback:
        require(trust is True or legacy, "explicit forward auth protocol policy required")
        expected["jlp-forward-auth"] = {"forwardAuth": {
            "address": "http://authentik-server.authentik.svc.cluster.local/outpost.goauthentik.io/auth/traefik",
            "trustForwardHeader": not legacy,
            "authRequestHeaders": ["Cookie", "Accept", "User-Agent"] + ([] if legacy else ["X-Forwarded-Proto"]),
            "maxResponseBodySize": 4194304,
            "authResponseHeaders": identity,
        }}
    route = one(routes, "IngressRoute")
    require(len(routes) == len(expected) + 1 and
            all(r["apiVersion"] == "traefik.io/v1alpha1" and not r["metadata"].get("annotations") for r in routes)
            and actual == expected,
            "missing or altered JLP access control")
    require(route["metadata"]["name"] == ("jlp-auth" if callback else APP)
            and route["spec"] == {"entryPoints": ["web"], "routes": [{
                "kind": "Rule",
                "match": RULE + (" && PathPrefix(`/outpost.goauthentik.io/`)" if callback else ""),
                "priority": 100 if callback else 10,
                "middlewares": [{"name": m} for m in expected],
                "services": [{"name": "authentik-server", "port": 80} if callback else
                             {"name": APP, "port": 8081}],
            }]}, "unexpected JLP route")


class BlueprintLoader(yaml.SafeLoader):
    """Treat Authentik references as data. Never resolve external values."""


def key_ref(loader, node):
    return ("KeyOf", loader.construct_scalar(node))


BlueprintLoader.add_constructor("!KeyOf", key_ref)
BlueprintLoader.add_constructor("!Find", lambda loader, n: ("Find", loader.construct_sequence(n, deep=True)))
BlueprintLoader.add_constructor("!Env", lambda loader, n: ("Env", loader.construct_scalar(n)))


def check_auth(auth, private, active=False):
    check_route(private, dormant=not active)
    callback = [i for i in auth if i["kind"] in {"IngressRoute", "Middleware"}
                and (i["metadata"]["name"].startswith("jlp-") or HOST in str(i.get("spec", {})))]
    if active:
        check_route(callback, callback=True)
        require(all(r["metadata"].get("namespace") == "authentik" for r in callback), "callback namespace")
    else:
        require(not callback, "public auth callback")
    sources = [i for i in auth if i["kind"] == "ConfigMap" and
               "homelab-sso.yaml" in i.get("data", {})]
    require(len(sources) == 1, "unique operator blueprint")
    source = sources[0]
    require(source["metadata"]["name"] == "authentik-blueprints" and
            source["metadata"]["namespace"] == "authentik", "operator blueprint source")
    data = source["data"]["homelab-sso.yaml"]
    entries = yaml.load(data, Loader=BlueprintLoader)["entries"]
    groups = {"jlp-operators"}
    for group in groups:
        record, = [e for e in entries if e.get("id") == group]
        require(record["model"] == "authentik_core.group" and record["identifiers"]["name"] == group,
                "wrong role group")
        require(record.get("attrs") == {"users": [("Find", ["authentik_core.user", ["username", "akadmin"]])]},
                "only akadmin may join the operator group")
    app, = [e for e in entries if e.get("id") == "jlp-application"]
    provider, = [e for e in entries if e.get("id") == "jlp-forward-provider"]
    require(app["model"] == "authentik_core.application" and app["identifiers"]["slug"] == APP and
            app["attrs"]["provider"] == ("KeyOf", "jlp-forward-provider") and
            app["attrs"]["policy_engine_mode"] == "all", "application identity")
    require(provider["model"] == "authentik_providers_proxy.proxyprovider" and
            provider["attrs"]["intercept_header_auth"] is False and
            provider["attrs"]["external_host"] == "https://jlp.dummysui.monster" and
            provider["attrs"]["mode"] == "forward_single", "unsafe identity provider")
    bindings = [e for e in entries if e["model"] == "authentik_policies.policybinding" and
                e.get("identifiers", {}).get("target") == ("KeyOf", "jlp-application")]
    require(len(bindings) == 1 and
            {b["identifiers"]["group"] for b in bindings} == {("KeyOf", g) for g in groups},
            "application bindings")
    for binding in bindings:
        attrs = binding["attrs"]
        require(attrs["enabled"] is True and attrs["failure_result"] is False and
                not attrs.get("negate") and not (set(attrs) & {"group", "policy", "user", "target"}),
                "inactive or unsafe binding")
    # Bind the callback, application, provider, operator group, policy binding
    # and attachment to the outpost. Include the complete original shared
    # blueprint and loader inputs so flow references and symbolic !Env names
    # are part of the approval without ever resolving credentials.
    outpost, = [e for e in entries if e.get("id") == "embedded-outpost"]
    refs = [p for p in outpost["attrs"]["providers"] if p == ("KeyOf", "jlp-forward-provider")]
    require(outpost["model"] == "authentik_outposts.outpost" and len(refs) == 1, "operator outpost")
    scoped = {**outpost, "attrs": {**outpost["attrs"], "providers": refs}}
    loaders = [i for i in auth if i["kind"] == "ExternalSecret" and
               (i["metadata"]["name"] == "authentik-config" or
                i["spec"].get("target", {}).get("name") == "authentik-config")]
    return [callback, app, provider, record, bindings, scoped, source, loaders]


if __name__ == "__main__":
    paper, auth, private = [list(yaml.safe_load_all(Path(p).read_text())) for p in sys.argv[1:]]
    identity = check_auth(auth, private, active=bool(one(paper, "Deployment")["spec"]["replicas"]))
    check_paper(paper, os.environ.get("JLP_APPROVED_PAPER_RELEASE", ""),
                os.environ.get("JLP_APPROVED_LIVE_RELEASE", ""), identity)
    print("JLP signer policy, private release, one-writer policy, operator-only routes and probes passed")
