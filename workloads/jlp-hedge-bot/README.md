# Restricted JLP monitoring

The PAPER monitor watches one Solana wallet and one Hyperliquid account. The application cannot sign, send transactions or switch into LIVE through the dashboard. The operator can adjust the validated strategy parameters and pause or resume observation-driven planning. The two automation flags remain disabled. PAPER and LIVE use different account-scoped state directories.

## Deployment and rollback

1. Install the protected policy on the target branch with zero replicas, controls disabled, and neither JLP ingress included. Keep this policy separate from the activation change. The retired digest is never runnable.
2. Review the existing private package grants and the protected JLP tag. Check the build run, its SBOM and provenance, source revision, non-root runtime, private pull and anonymous denial. The repository variable `JLP_APPROVED_PAPER_RELEASE` must match `ghcr.io/web3-frozen/jlp-hedge-bot@sha256:<digest> <source-sha> <run-id>/<attempt>` exactly. Set it only for a verified release. Protect the workflow and approver access separately.
3. Render the profiles below before applying. For activation, pin both containers to the same approved digest, record the source and build on the pod template, set one replica with `Recreate`, enable controls and include both JLP ingresses. Verify the application and outpost deny unlisted clients. Expose the Cloudflare hostname only for the restricted profile. Never open a direct service or widen the allowlist to debug access.
4. To suspend, disable the JLP edge route, remove both ingress entries, turn off controls and return to zero replicas. Preserve the volume, journal and STOP state. A policy change also requires zero replicas. Review a replacement image and update its separate approval before restarting.

The watcher ExternalSecret asks the Infisical provider for exactly two public JSON properties. Its v2 template has replace-only output. Invalid data fails rendering. The daemon additionally validates both public addresses. If the source changes, verify the new pair independently and roll the pod deliberately, as environment variables do not hot-reload. The dedicated image pull secret stays with kubelet. Keep signing and Telegram secrets out of this workload.

The same single IP is required at both routes, including the Authentik callback. The proxy strips identity headers before forward auth and the application checks the origin, host, verified user, group and application slug. Only `akadmin` is assigned to `jlp-operators`. The named operator must still authenticate. Headless checks cannot certify a real authenticated session.

Traefik receives HTTP from the tunnel. Both public paths require the original HTTPS and source checks before removing identity and forwarded headers. The next middleware sets the approved HTTPS origin and port 443. ForwardAuth uses those values and the actual request path and method to construct the return URL. Traefik 3.8 automatically adds its managed forwarded headers to the auth allowlist, so keep the full sanitizer and middleware order. The old route file is valid only while unmounted at zero replicas.

JLP audit history stays on its private volume. Shared log shipping is intentionally excluded from this profile. Use the authenticated dashboard for operator history and the dedicated Prometheus rules for health alerts.

## Checks

From the repository root, render to a fresh directory and run the guard with the release approval provided by the trusted environment.

```sh
work=$(mktemp -d)
kubectl kustomize workloads/jlp-hedge-bot > "$work/paper.yaml"
kubectl kustomize platform/authentik > "$work/auth.yaml"
python3 scripts/check_jlp_paper.py "$work/paper.yaml" "$work/auth.yaml" workloads/jlp-hedge-bot/ingress.yaml
PYTHONPATH=scripts python3 -m pytest -q tests/test_jlp_paper.py
```

Prometheus alone can scrape port 8080. `/healthz` reports process liveness, `/monitorz` reports recent PAPER cycles even when an account is unavailable, and `/readyz` separately reports whether an account evaluation is fresh. A successful monitoring check does not imply the wallet is funded or execution is ready. Inspect the account, pending-order, transaction, STOP and stale-data alerts independently. Production trade enablement requires a separate deployment and explicit authorization.
