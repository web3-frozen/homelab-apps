# Restricted JLP strategy

Pacifica Plan B uses a dedicated Solana owner. PAPER simulates an opening using public data and an unsigned transaction. Starting LIVE requires a separate approved deployment. The dashboard cannot change the execution mode, signer, owner or the 1,000 USDC principal limit. PAPER and LIVE have separate account-scoped ledgers on the same persistent volume. The legacy Hyperliquid profile is watch-only.

## Deployment and rollback

1. Install the protected policy on the target branch with zero replicas, controls disabled, and neither JLP ingress included. Keep this policy separate from the activation change. The retired digest is never runnable.
2. Review the existing private package grants and the protected JLP tag. Check the build run, its SBOM and provenance, source revision, non-root runtime, private pull and anonymous denial. The repository variable `JLP_APPROVED_PAPER_RELEASE` must match `ghcr.io/web3-frozen/jlp-hedge-bot@sha256:<digest> <source-sha> <run-id>/<attempt>` exactly. Set it only for a verified release. Protect the workflow and approver access separately.
3. Render the profiles below before applying. For activation, pin both containers to the same approved digest, record the source and build on the pod template, set one replica with `Recreate`, enable controls and include both JLP ingresses. Verify the application and outpost deny unlisted clients. Expose the Cloudflare hostname only for the restricted profile. Never open a direct service or widen the allowlist to debug access.
4. For this dedicated account follow the single-deposit procedure below first. Every active deployment requires exactly 10 USDC as its initial funding amount. Zero is reserved for the stopped profile. Start the regular Pacifica PAPER profile with auto-open planning and public history enabled, no signer and the exact verified margin specified by the profile. Require a recent `JLP_CHECK PAPER OPEN_VERIFIED NONE OK OK RECORDED`. This includes the unsigned 960 USDC purchase and 360 USDC loan preflight with three hedge previews. A valid volume proof binds the release, account and settings for 24 hours. Resolve STOP, missing data or mismatches before promotion.
5. For a separately authorized LIVE rollout, verify exactly the same owner, release, state volume, risk settings and ingress. Add only the two mounted Solana files defined by `SIGNER_SPEC`, with mode 0440 for the non-root bot. The init container must have no access. Keep the existing PAPER release approval. In `JLP_APPROVED_LIVE_RELEASE`, bind the release to the SHA-256 of all rendered bot resources plus the JLP Authentik group, application, policy, proxy, outpost attachment and callback, including the shared SSO blueprint and Authentik configuration projection, as calculated by the protected `live_approval` function. Do not copy this value from untrusted PR output. An unsigned approval alone cannot enable LIVE. Changes to the shared blueprint or its loading configuration also require reviewing the resulting scope before merging while LIVE is active.
6. Verify `JLP_CHECK LIVE HEDGED CREDITED OK OK RECORDED` and inspect the operation journal for both receipts, deposit, three shorts, pending actions, debt and fresh NAV. In-flight credit can leave an unhedged position. Never retry by deleting journal entries or switching to a new owner.
7. Pausing the keeper blocks protective actions too. Before scaling an active strategy to zero, reconcile all open obligations and arrange continuous risk coverage. For an empty account, remove both routes, signer projection and mounts, turn off LIVE, controls and auto-open, then return to zero replicas. Preserve the PVC and STOP state. Changing the protected policy itself requires the zero-replica stage. Verify any replacement release against outstanding obligations before promotion.

### RPC access

Active Pacifica deployments require `PLAN_B_RPC_PAIR=alchemy-helius`. The main container gets the Alchemy Solana mainnet v2 endpoint through `SOLANA_RPC_URL` and the Helius mainnet archive through `SOLANA_RPC_FALLBACK_URL`. Each has a separate immutable, owner-managed ExternalSecret, sourced only from `JLP_ALCHEMY_API_KEY` or `JLP_HELIUS_API_KEY` in Infisical. The templates validate the key format and fix the hosts. Keep both URLs and keys out of Git, ConfigMaps, init containers, logs and diagnostics. Both providers independently check history and receipt evidence. Only the primary bounds the signing slot and broadcasts. Preserve the same-slot check and require a new matching unsigned rehearsal after either endpoint changes.

The controller creates both immutable RPC Secrets once. Both new projections use dedicated, independently generated names. Before provisioning check for collisions in the cluster and confirm that the target is unoccupied. An Argo tree only covers managed resources. Verify healthy ExternalSecrets, matching owner UIDs and target creation times that do not predate the owner. Never adopt an existing unowned Secret. Pin the deployment UID, bound PVC UID, persistent volume identity, both state mounts and archive identities across rollouts. Preserve the existing ledger during rollback. A creation failure or invalid value must leave the keeper unavailable. An absent, unavailable or inconsistent archive must stop the corresponding preflight. Never authorize a deposit based on one provider.

Keep the exact approved credential valid in Infisical and retain its protected version for rollback. The complete RPC URL is part of the approval fingerprint. Once the opening is recorded, a new PAPER run cannot change it. While there is debt, an open position or an unsettled action, do not rotate or revoke the working credential or replace the approved image. If a configuration change has already interrupted protection, monitor both venues, arrange manual risk coverage and restore the original audited release, owner, configuration, approved Secret version and PVC. Check that recovery reads the original journal without a second deposit. If the original credential is compromised or unavailable, stop automated promotion and reconcile positions manually under separate authorization. Never clear transaction records or create a fresh allowance.

Only rotate after reconciling all obligations, with separate review for any retained opening record. For a stopped, empty profile remove the dedicated archive reference and resource alongside the routes, restore the dormant RPC setting and keep the original PVC. Test any new endpoint in PAPER before signing.

### Wallet and access

The Pacifica watcher projects only the Solana public field from Infisical. The legacy watcher also projects an EVM address. Their v2 output templates reject invalid input. The image pull credential stays with kubelet. Active Pacifica deployments project `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` exclusively through a dedicated immutable ExternalSecret (`jlp-pacifica-telegram-8db7fa62ca750ce6f0d735fc79896263`) sourced from `INFRA_TELEGRAM_BOT_TOKEN` and `INFRA_TELEGRAM_BOT_CHAT_ID` with ESO v2 format validation, kept out of ConfigMaps and init containers. Signing is enabled only in the distinct LIVE manifest. Any change in owner or secret identity requires a new review. Never print material from a Kubernetes Secret.

The same single IP is required at both routes, including the Authentik callback. The proxy strips identity headers before forward auth and the application checks the origin, host, verified user, group and application slug. Only `akadmin` is assigned to `jlp-operators`. The named operator must still authenticate. Headless checks cannot certify a real authenticated session.

Traefik receives HTTP from the tunnel. Both public paths require the original HTTPS and source checks before removing identity and forwarded headers. The next middleware sets the approved HTTPS origin and port 443. ForwardAuth uses those values and the actual request path and method to construct the return URL. Traefik 3.8 automatically adds its managed forwarded headers to the auth allowlist, so keep the full sanitizer and middleware order. The old route file is valid only while unmounted at zero replicas.

JLP audit history stays on its private volume. Shared log shipping is intentionally excluded from this profile. Use the authenticated dashboard for operator history and the dedicated Prometheus rules for health alerts.

## Single-deposit procedure

Use this profile only for a separately approved first deposit on the same never-funded Solana main account. Keep both the journal and the single-use marker on the original PVC. The 10 USDC counts against the 1,000 USDC principal limit.

1. For the activation rehearsal set `PACIFICA_ACTIVATION_ONLY=true`, `PACIFICA_PREFUNDED_USDC=10`, `AUTO_OPEN=false` and `AUTO_LOOP_REBALANCE=false`. Require `JLP_CHECK PAPER ACTIVATION_READY NONE OK OK RECORDED`. This proof expires in 30 minutes. Use the activation budget of 1 action per day, 20 USDC per action and 100 USDC daily turnover. These are configuration ceilings. The activation signer accepts only the 10 USDC deposit and rejects vault instructions. The 18% rate screen checks market conditions for a later opening.
2. Separately approve the exact activation LIVE render with the Solana signer mounted only on the keeper. Omit `PACIFICA_ALLOW_OWNER_SIGNING`. This role may attempt one 10 USDC payment. It cannot borrow or place orders. If submission or credit is uncertain, reconcile the original reference. Never send another payment or discard the persistent state.
3. Require `JLP_CHECK LIVE ACTIVATED NONE OK OK RECORDED` and retire the activation approval. Return to PAPER without any signer. Omit `PACIFICA_ACTIVATION_ONLY` entirely, keep `PACIFICA_PREFUNDED_USDC=10`, restore the regular execution budget and enable ordinary auto-open planning. Only a new `OPEN_VERIFIED` proof and a separate approval of the regular LIVE render permit borrowing. Include `PACIFICA_ALLOW_OWNER_SIGNING=true` only for this regular LIVE release.
4. The intended margin transfer after the loan is 350 USDC, taking total margin to 360 USDC. The wallet retains a 40 USDC strategy reserve and all excluded principal. Check the subsequent credit, three hedges, operation history and fresh NAV. A pending transfer can leave exposure. A ready pod alone cannot confirm a working hedge.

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

### Journal continuity during restarts

`JlpJournalRegression` checks the operation log's highest ID, funding receipt count, gross adjustment count and the count, length of the longest gap and latest end time of recorded valuation gaps. These values come from the state volume. Process counters and signed funding differences can decrease normally and are excluded. The recording rule samples LIVE Pacifica after an attempt has loaded both audit tables, including a first poll that fails reconciliation. It takes the lowest value per field across pods, so another pod's higher value cannot hide a regression.

A drop below a recorded value from the last 24 hours raises one critical alert per namespace and cluster. It stays active for 15 minutes after the last detected drop. The comparison needs a previous sample in Prometheus. A drop that recovers before the next observation, a lost baseline or a replacement with matching or higher counters can escape detection. Equal receipt counts alone cannot establish continuity.

Preserve the PVC, database and associated WAL together. Compare `jlp_bot:live_journal_min` by `journal_field` with the original pod series and the storage timeline. Verify the last durable mark, pending operations, fills and receipts before any recovery write. A healthy volume and a fresh account poll do not establish that the earlier history survived. The alert neither pauses the keeper nor authorizes a restore or a trade.

The monitoring namespace routes only critical `JlpJournalRegression` events from `jlp-hedge-bot` to the existing infrastructure chat. The message has fixed text and the alert status, with no pod names, measurements or account details. The keeper's own Telegram notifications have a separate delivery path. A resolved notification means the rule has cleared. It cannot certify a recovery.
