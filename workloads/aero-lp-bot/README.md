# Aero LP Bot (`aero-lp-bot`)

Automated Ethereum Aero `USDC/USDT` CL1 (`0x2d90ebffc87bbe29e4d78e7627adfe9d0f3d7978`) concentrated-liquidity keeper and Base AERO → native USDC reward cashout daemon (`Aero Bot v1.2`).

Argo CD auto-discovers this workload from `workloads/aero-lp-bot` and deploys the private GHCR image (`ghcr.io/web3-frozen/aero-lp-bot`) pinned by immutable digest in `kustomization.yaml`.

## Default safe mode (`LIVE_ENABLED=false`)

Out of the box this Deployment starts in **read-only Paper + Monitor mode**:

- Never decrypts private keys or broadcasts transactions.
- Verifies dual Ethereum & Base RPCs, monitors pool tick, active 2-tick staked depth, live Base AERO/USDC bid, daily USD emissions, and gas guards.
- Exposes `/healthz`, `/readyz`, and `/metrics` on ClusterIP `:8080` (scraped by Prometheus via `ServiceMonitor`, alerted via `PrometheusRule`).
- Pushes Telegram threshold alerts (daily emissions `< $1,350`, active 2-tick stake `> $3.3M`, sustained gas `> 0.50 gwei`) and a daily `09:00 HKT` digest using the shared `INFRA_TELEGRAM_BOT_TOKEN` and `INFRA_TELEGRAM_BOT_CHAT_ID` Infisical keys.

## Private GHCR image pull

`external-secret.yaml` syncs the existing shared `BTC_TQQQ_GHCR_READ_TOKEN` (`read:packages` classic PAT) from Infisical into `ghcr-pull-secret`. No extra GHCR credential is needed for Paper mode.

## Cutover to Live trading (`$10,000` smoke test → `$50,000` target)

> **Security rule:** Never store plaintext private keys in Git, ConfigMaps, or environment variables. Only Ethereum V3 scrypt encrypted keystores mounted as read-only `0440` files are accepted.

1. **Generate a dedicated hot wallet locally** on your trusted workstation (not on the cluster):
   ```bash
   git clone https://github.com/web3-frozen/aero-lp-bot.git
   cd aero-lp-bot && npm ci --ignore-scripts && npm run build
   node dist/cli.js init
   # Note the address printed; back up ~/.aero-usdc-bot/keystore.json and passphrase offline separately.
   ```
2. **Add encrypted keystore material to Infisical** (project `homelab`, environment `prod`, path `/`):
   - `AERO_LP_KEYSTORE_JSON`: exact JSON contents of `keystore.json`
   - `AERO_LP_KEYSTORE_PASSPHRASE`: the strong passphrase (≥16 ASCII chars, ≥6 distinct chars)
3. **Add `keystore-external-secret.yaml`** to `workloads/aero-lp-bot/` and list it in `kustomization.yaml`:
   ```yaml
   apiVersion: external-secrets.io/v1
   kind: ExternalSecret
   metadata:
     name: aero-lp-bot-keystore
     annotations:
       argocd.argoproj.io/sync-wave: "-1"
   spec:
     secretStoreRef:
       kind: ClusterSecretStore
       name: infisical
     target:
       name: aero-lp-bot-keystore
       creationPolicy: Owner
     data:
       - secretKey: keystore.json
         remoteRef:
           key: AERO_LP_KEYSTORE_JSON
       - secretKey: passphrase
         remoteRef:
           key: AERO_LP_KEYSTORE_PASSPHRASE
   ```
4. **Verify Paper telemetry first** (`kubectl -n aero-lp-bot logs deploy/aero-lp-bot` and confirm daily Telegram digest arrives).
5. **Fund the dedicated EOA** for the initial `$10,000` smoke test:
   - Ethereum mainnet: `10,000 USDT` + `0.05 ETH` (gas + `0.005 ETH` safety reserve)
   - Base mainnet (same address): `0.002 ETH` (for AERO → native USDC cashout)
6. **Flip `LIVE_ENABLED: "true"`** in `configmap.yaml` via PR. On startup the daemon reconciles both journals, verifies the funded balance, opens the initial 2-tick position, and begins automated rolling & Base cashout.
7. **Scaling from `$10,000` to `$50,000` (`$1.00` gas cap)**:
   - Because `aero-lp-bot` never silently adds capital to an existing NFT, cleanly exit the `$10k` test position (`kubectl -n aero-lp-bot exec deploy/aero-lp-bot -- node dist/cli.js pause`, then `exit --live` interactively), fund `50,000 USDT` + `0.08–0.10 ETH`, update `AMOUNT_USD: "50000"` and `GAS_CAP_USD: "1"` in `configmap.yaml`, and remove the STOP file (`resume`).

## Routine Operations

- **Inspect live state (read-only, safe while running)**:
  ```bash
  kubectl -n aero-lp-bot exec deploy/aero-lp-bot -- node dist/cli.js status
  kubectl -n aero-lp-bot exec deploy/aero-lp-bot -- node dist/cli.js status-base
  ```
- **When halted (`AeroLpBotHalted` alert)**: The daemon automatically releases its SQLite writer leases before parking in halted state, so you can immediately run `sync`, `ack <tx>`, `ack-base <tx>`, `reanchor --amount <N> --live`, or `exit --live` via `kubectl exec` without scaling the Deployment down first. After resolving the cause, restart the pod (`kubectl -n aero-lp-bot rollout restart deploy/aero-lp-bot`).
- **ETH top-up**: Alert fires when Ethereum ETH drops below `0.025 ETH` (recommended refill back to `0.05–0.10 ETH`).
