# Restricted JLP strategy

Pacifica Plan B uses a dedicated Solana owner. PAPER simulates an opening using public data and an unsigned transaction. Starting LIVE requires a separate approved deployment. The dashboard cannot change the execution mode, signer, owner or the 1,000 USDC principal limit. PAPER and LIVE have separate account-scoped ledgers on the same persistent volume. The legacy Hyperliquid profile is watch-only.

## Deployment and rollback

1. Install the protected policy on the target branch with zero replicas, controls disabled, and neither JLP ingress included. Keep this policy separate from the activation change. The retired digest is never runnable.
2. Review the existing private package grants and the protected JLP tag. Check the build run, its SBOM and provenance, source revision, non-root runtime, private pull and anonymous denial. The repository variable `JLP_APPROVED_PAPER_RELEASE` must match `ghcr.io/web3-frozen/jlp-hedge-bot@sha256:<digest> <source-sha> <run-id>/<attempt>` exactly. Set it only for a verified release. Protect the workflow and approver access separately.
3. Render the profiles below before applying. For activation, pin both containers to the same approved digest, record the source and build on the pod template, set one replica with `Recreate`, enable controls and include both JLP ingresses. Verify the application and outpost deny unlisted clients. Expose the Cloudflare hostname only for the restricted profile. Never open a direct service or widen the allowlist to debug access.
4. Start Pacifica in PAPER with auto-open planning enabled and public history enabled, no credentials and no inbound margin. Require a recent `JLP_CHECK PAPER OPEN_VERIFIED NONE OK OK RECORDED`. This includes the unsigned 960 USDC purchase and 360 USDC loan preflight with three hedge previews. A valid volume proof binds the release, account and settings for 24 hours. Resolve STOP, missing data or mismatches before promotion.
5. For a separately authorized LIVE rollout, verify exactly the same owner, release, state volume, risk settings and ingress. Add only the two mounted Solana files defined by `SIGNER_SPEC`, with mode 0440 for the non-root bot. The init container must have no access. Keep the existing PAPER release approval. In `JLP_APPROVED_LIVE_RELEASE`, bind the release to the SHA-256 of all rendered bot resources plus the JLP Authentik group, application, policy, proxy, outpost attachment and callback, including the shared SSO blueprint and Authentik configuration projection, as calculated by the protected `live_approval` function. Do not copy this value from untrusted PR output. An unsigned approval alone cannot enable LIVE. Changes to the shared blueprint or its loading configuration also require reviewing the resulting scope before merging while LIVE is active.
6. Verify `JLP_CHECK LIVE HEDGED CREDITED OK OK RECORDED` and inspect the operation journal for both receipts, deposit, three shorts, pending actions, debt and fresh NAV. In-flight credit can leave an unhedged position. Never retry by deleting journal entries or switching to a new owner.
7. Pausing the keeper blocks protective actions too. Before scaling an active strategy to zero, reconcile all open obligations and arrange continuous risk coverage. For an empty account, remove both routes, signer projection and mounts, turn off LIVE, controls and auto-open, then return to zero replicas. Preserve the PVC and STOP state. Changing the protected policy itself requires the zero-replica stage. Verify any replacement release against outstanding obligations before promotion.

The Pacifica watcher projects only the Solana public field from Infisical. The legacy watcher also projects an EVM address. Their v2 output templates reject invalid input. The image pull credential stays with kubelet. Telegram credentials are excluded. Signing is enabled only in the distinct LIVE manifest. Any change in owner or secret identity requires a new review. Never print material from a Kubernetes Secret.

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

Prometheus alone can scrape port 8080. `/healthz` reports process liveness, `/monitorz` reports recent monitoring cycles even when an account is unavailable, and `/readyz` separately reports whether an account evaluation is fresh. A successful monitoring check does not imply the wallet is funded or execution is ready. Inspect the account, pending-order, transaction, STOP and stale-data alerts independently. Production trade enablement requires a separate deployment and explicit authorization.
