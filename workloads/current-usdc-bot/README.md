# Current Finance 1x USDC Keeper (`current-usdc-bot`)

Automated Sui Mainnet pure 1x USDC lending keeper on **Current Finance `MainMarket`** (E-Mode 0, zero leverage), weekly SUI incentive harvest + DeepBook v3 `SUI → USDC` swap + auto-compound daemon, anti-exploit emergency withdraw guard, and real-time dashboard (`https://current.dummysui.monster`).

Argo CD auto-discovers this workload from `workloads/current-usdc-bot` and deploys the private GHCR image (`ghcr.io/web3-frozen/current-usdc-bot`) pinned by immutable digest in `kustomization.yaml`.

## Real-Time Dashboard & Control Plane (`https://current.dummysui.monster`)

- **Defense-in-depth access protection**:
  1. Traefik IP allowlist (`221.124.77.37/32`) + `CF-Connecting-IP` check + header sanitization (`current-strip-identity`).
  2. Native Authentik OIDC SSO (`Authorization Code + PKCE S256` + `RS256` JWKS signature verification + `__Host-current_session` `HttpOnly; Secure; SameSite=Lax` HMAC cookie), restricted to `current-operators` (`akadmin`) in an isolated Authentik blueprint (`platform/authentik/current-blueprints.yaml`) without touching the shared `homelab-sso.yaml` blueprint.
  3. Port isolation: unauthenticated probes & Prometheus `/metrics` live on port `8080` (reachable only from `monitoring` namespace), while the admin UI & `/api/*` live on port `8081` (reachable only from `kube-system/traefik`) and require a verified OIDC session, `Origin: https://current.dummysui.monster`, and `X-Requested-With: current-dashboard`.

## Required Infisical Secrets (`homelab` / `prod` / `/`)

All credentials are synced via External Secrets Operator from `ClusterSecretStore/infisical`:

- **Shared existing keys**:
  - `BTC_TQQQ_GHCR_READ_TOKEN` → `ghcr-pull-secret` (classic PAT with `read:packages` for private `ghcr.io/web3-frozen/current-usdc-bot`)
  - `INFRA_TELEGRAM_BOT_TOKEN` & `INFRA_TELEGRAM_BOT_CHAT_ID` → `current-usdc-bot-telegram`
- **Dedicated Sui strategy wallet key** (`wallet-external-secret.yaml` → `current-usdc-bot-wallet`, mounted read-only `0440` at `/var/run/current-wallet/private.key`, NEVER projected into env vars, ConfigMaps, or init containers):
  - `CURRENT_SUI_PRIVATE_KEY`: dedicated Sui wallet Bech32 private key (`suiprivkey1...`) or 64-char Ed25519 hex key.
  - *(Optional double-layer encrypted keystore)*: the Deployment also mounts optional Secret `current-usdc-bot-keystore` at `/var/run/current-keystore` (`keystore.json` + `passphrase`, created with `node dist/cli.js init` or `import`), which takes precedence automatically if provisioned.

## Default Safe Mode (`LIVE_ENABLED=false`)

- Starts in read-only `PAPER` mode by default. Even after `CURRENT_SUI_PRIVATE_KEY` is added to Infisical, `wallet.ts` derives only the public Sui address for live dashboard monitoring and drops the signer (`signer = null`) until `LIVE_ENABLED: "true"` is explicitly set in `configmap.yaml`.

## Cutover to Live Operations

1. Create a **dedicated Sui wallet** (do NOT reuse your main personal wallet) and add its `suiprivkey1...` to Infisical (`homelab` / `prod` / `/`) under key **`CURRENT_SUI_PRIVATE_KEY`**.
2. Wait ~1 minute (or force ExternalSecret sync), then open `https://current.dummysui.monster` via Authentik SSO and confirm your expected `0x...` Sui wallet address and live Current Finance MainMarket pool APR / cash metrics appear cleanly.
3. Fund the dedicated Sui wallet with:
   - Native Sui USDC (`0xdba346...::usdc::USDC`) you want deployed at 1x on Current MainMarket
   - At least `1.5–2.0 SUI` for transaction gas (weekly harvests will automatically top SUI back up to `TARGET_SUI_GAS=1.5 SUI` before selling the remainder into USDC).
4. Flip `LIVE_ENABLED: "true"` in `workloads/current-usdc-bot/configmap.yaml` via PR.
