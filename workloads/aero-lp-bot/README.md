# Aero LP Bot (`aero-lp-bot`)

Automated Ethereum Aero `USDC/USDT` CL1 (`0x2d90ebffc87bbe29e4d78e7627adfe9d0f3d7978`) concentrated-liquidity keeper, Base AERO → native USDC reward cashout daemon, and real-time reporting/tuning web dashboard (`Aero Bot v1.3`).

Argo CD auto-discovers this workload from `workloads/aero-lp-bot` and deploys the private GHCR image (`ghcr.io/web3-frozen/aero-lp-bot`) pinned by immutable digest in `kustomization.yaml`.

## Real-time Dashboard & Control Plane (`https://aero.dummysui.monster`)

- **Access protection (defense-in-depth)**:
  1. Traefik IP Allowlist (`221.124.77.37/32`) on both the app route and the `/outpost.goauthentik.io/` callback route.
  2. Authentik SSO `ForwardAuth` (`aero-forward` proxy provider in `platform/authentik/authentik-blueprints.yaml`).
  3. Port isolation: unauthenticated probes & Prometheus `/metrics` live on port `8080` (reachable only from `monitoring` namespace), while the admin UI & `/api/*` live on dedicated port `8081` (reachable only from `kube-system/traefik`) and require `X-authentik-username`, `Origin: https://aero.dummysui.monster`, and `X-Requested-With: aero-dashboard`.
- **Capabilities**:
  - Live pool tick, 2-tick staked depth, daily USD emissions, Base AERO/USDC bid, estimated gross APR, wallet balances (Ethereum + Base), active NFT & v1.2 3-tier principal floor, 24h gas budgets, and 30-day persisted trend charts (`telemetry.sqlite` on Longhorn PVC).
  - Hot-tunable runtime overrides (`gasCapUsd`, `rewardsRoute`, `recoverExpired`, alert thresholds, digest hour; plus `amountUsd`/`width` when flat), persisted atomically to `runtime-config.json` with full actor audit log + Telegram notifications.
  - Emergency `STOP` pause, typed-confirmation `RESUME`, and manual Telegram digest trigger.
  - Hard invariants (`LIVE_ENABLED`, 97% LP floor, contract addresses, keystore/secrets) cannot be read or modified from the web UI.

## Required Infisical Secrets (`homelab` / `prod` / `/`)

All credentials are synced via External Secrets Operator from the cluster `infisical` `ClusterSecretStore`:

- **Shared existing keys**:
  - `BTC_TQQQ_GHCR_READ_TOKEN` → `ghcr-pull-secret` (classic PAT with `read:packages` for private `ghcr.io/web3-frozen/aero-lp-bot`)
  - `INFRA_TELEGRAM_BOT_TOKEN` & `INFRA_TELEGRAM_BOT_CHAT_ID` → `aero-lp-bot-telegram`
- **Dedicated wallet keystore keys** (`keystore-external-secret.yaml` → `aero-lp-bot-keystore`, mounted read-only `0440`):
  - `AERO_LP_KEYSTORE_JSON`: Ethereum V3 scrypt keystore JSON (`"Crypto"`, `scrypt N=131072`, `aes-128-ctr`)
  - `AERO_LP_KEYSTORE_PASSPHRASE`: strong passphrase (≥16 printable ASCII chars, ≥6 distinct chars)

To generate or import a dedicated hot wallet on a trusted workstation (never pass plaintext private keys in Git, env vars, or CLI flags):

```bash
git clone https://github.com/web3-frozen/aero-lp-bot.git
cd aero-lp-bot && npm ci --ignore-scripts && npm run build
node dist/cli.js init   # or `node dist/cli.js import` for an existing dedicated EOA
# Back up ~/.aero-usdc-bot/keystore.json and the passphrase offline separately,
# then upload both to Infisical as AERO_LP_KEYSTORE_JSON and AERO_LP_KEYSTORE_PASSPHRASE.
```

## Default Safe Mode (`LIVE_ENABLED=false`)

- `keystore-external-secret.yaml` syncs `AERO_LP_KEYSTORE_JSON` and `AERO_LP_KEYSTORE_PASSPHRASE` from Infisical into `aero-lp-bot-keystore` (mounted read-only `0440`).
- While `LIVE_ENABLED="false"`, the daemon **never reads the passphrase or decrypts the private key**. It reads only the public wallet address from `keystore.json` so the dashboard and daily `09:00 HKT` Telegram digest monitor your real wallet balances alongside live pool conditions.

## Cutover to Live Trading (`$10,000` smoke test → `$50,000` target)

1. Confirm `https://aero.dummysui.monster` loads via Authentik SSO and displays your expected wallet address and live pool metrics.
2. Fund the dedicated EOA for the initial `$10,000` smoke test:
   - Ethereum mainnet: `10,000 USDT` + `0.05 ETH` (gas + `0.005 ETH` safety reserve)
   - Base mainnet (same address): `0.002 ETH` (for AERO → native USDC cashout)
3. Flip `LIVE_ENABLED: "true"` in `configmap.yaml` via PR. On startup the daemon reconciles journals, verifies balances, opens the 2-tick LP, and manages rolling + Base cashout automatically.
4. **Scaling from `$10,000` to `$50,000` (`$1.00` gas cap)**:
   - Pause the bot (`Pause` button or `node dist/cli.js pause`), cleanly exit the `$10k` position (`exit --live`), fund `50,000 USDT` + `0.08–0.10 ETH`, update `AMOUNT_USD: "50000"` and `GAS_CAP_USD: "1"` (in `configmap.yaml` or via dashboard once flat), remove `STOP`, and restart the Deployment.

## Routine Operations

- **Inspect live state (read-only)**:
  ```bash
  kubectl -n aero-lp-bot exec deploy/aero-lp-bot -- node dist/cli.js status
  kubectl -n aero-lp-bot exec deploy/aero-lp-bot -- node dist/cli.js status-base
  ```
- **When halted (`AeroLpBotHalted` alert)**: SQLite writer leases are released automatically before parking, so you can run `sync`, `ack <tx>`, `ack-base <tx>`, `reanchor --amount <N> --live`, or `exit --live` immediately via `kubectl exec`, then run `kubectl -n aero-lp-bot rollout restart deploy/aero-lp-bot`.
