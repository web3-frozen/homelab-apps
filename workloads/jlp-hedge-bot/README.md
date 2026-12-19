# JLP Hedge Bot (`jlp-hedge-bot`)

Automated 1.7x JLP delta-neutral carry daemon combining **Jupiter Lend Vault #8 (`JLP/USDC`)** on Solana with **Hyperliquid perpetual shorts (`SOL`, `ETH`, `BTC`)**, real-time risk guardrails, Telegram alerts, and an Authentik-protected web dashboard.

Argo CD auto-discovers this workload from `workloads/jlp-hedge-bot` and deploys the private GHCR image (`ghcr.io/web3-frozen/jlp-hedge-bot`) pinned by immutable digest in `kustomization.yaml`.

## Real-time Dashboard & Control Plane (`https://jlp.dummysui.monster`)

- **Defense-in-depth access control**:
  1. Traefik IP Allowlist (`221.124.77.37/32`) on both the app route and `/outpost.goauthentik.io/`.
  2. Authentik SSO `ForwardAuth` (`jlp-forward` proxy provider in `platform/authentik/authentik-blueprints.yaml`).
  3. Port isolation: unauthenticated probes & Prometheus `/metrics` live on port `8080` (reachable only from `monitoring` namespace), while the admin UI & `/api/*` live on port `8081` (reachable only from `kube-system/traefik`) and require `X-authentik-username`, `Origin: https://jlp.dummysui.monster`, and `X-Requested-With: jlp-dashboard`.
- **Risk guardrails & priority engine**:
  1. **Priority 1 (`EMERGENCY_HL_TRIM`)**: reduceOnly short trim if Hyperliquid leverage >= `3.5x` or min liquidation distance <= `22%`.
  2. **Priority 2 (`EMERGENCY_SOL_DELEVERAGE`)**: chunked safe JLP withdraw + USDC repay staying below `CF - 5%` (`80%`) if Vault #8 LTV >= `65%` (liquidation threshold `90%`).
  3. **Priority 3 (`REBALANCE_HL_DELTA`)**: maintains OI-adjusted `SOL/ETH/BTC` perp shorts within `±4%` drift band (`$15` minimum order).
  4. **Priority 4 (`REBALANCE_SOL_LEVERAGE`)**: keeps JLP leverage in `[1.45x, 1.95x]` around `1.7x`, capped by Hyperliquid margin headroom.

## Required Infisical Secrets (`homelab` / `prod` / `/`)

- **Shared existing keys (reused)**:
  - `BTC_TQQQ_GHCR_READ_TOKEN` → `ghcr-pull-secret`
  - `INFRA_TELEGRAM_BOT_TOKEN` & `INFRA_TELEGRAM_BOT_CHAT_ID` → `jlp-hedge-bot-telegram`
- **Dedicated wallet & API agent keys** (`keystore-external-secret.yaml` → `jlp-hedge-bot-secrets`, mounted read-only `0440`, optional in Paper mode):
  - `JLP_SOLANA_KEYSTORE_JSON`: scrypt + AES-256-GCM encrypted Solana keystore generated via `node dist/cli.js import-solana`
  - `JLP_SOLANA_KEYSTORE_PASSPHRASE`: passphrase for the Solana keystore (>=12 chars)
  - `JLP_HL_AGENT_PRIVATE_KEY`: Hyperliquid **non-withdrawing API Wallet (Agent)** private key (`0x...`, must differ from `HL_MASTER_ADDRESS`)

## Default Safe Mode (`LIVE_ENABLED=false`) & Cutover

1. Deploy in `LIVE_ENABLED: "false"` (Paper/Monitor mode) and confirm `https://jlp.dummysui.monster` loads via Authentik SSO.
2. Fill `SOLANA_WALLET_ADDRESS` and `HL_MASTER_ADDRESS` in `configmap.yaml` to monitor live Vault #8 and Hyperliquid positions.
3. Add the three `JLP_*` keys in Infisical and verify ExternalSecret `jlp-hedge-bot-secrets` syncs cleanly.
4. Flip `LIVE_ENABLED: "true"` (and `AUTO_OPEN: "true"` only if you want automated initial 1.7x loop entry) via PR.
