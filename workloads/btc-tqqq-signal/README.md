# BTC/TQQQ signal and broker CronJobs

The signal CronJob runs daily at 08:20 Hong Kong time (Asia/Hong_Kong) and
emits signals to the Job log. Argo CD deploys the private GHCR image pinned by
digest in kustomization.yaml.

The broker CronJobs run from the same image and share a small Longhorn volume
for SQLite ledgers and the Webull token cache. They are split into two
independently gated flows:

| Flow | Broker CronJobs | Gate |
|---|---|---|
| A | `btc-tqqq-binance`, `btc-tqqq-webull` | `FLOW_A_ENABLED` |
| B | `btc-tqqq-bitget`, `btc-tqqq-bitget-equity`, `btc-tqqq-hype` | `FLOW_B_ENABLED` |

- `btc-tqqq-binance` runs on Monday at 08:20 HKT and exits without evaluating
  market data while Flow A is disabled.
- `btc-tqqq-webull` runs before each US regular-session open and also exits
  while Flow A is disabled. When enabled, the model skips days that are not its
  weekly execution window and uses credentials from Infisical.
- `btc-tqqq-bitget` runs the full BTC decision on Monday at 22:35 HKT
  (14:35 UTC), including entries, trims, exits and weight adjustments. It
  also rechecks HYPE with the same per-day order ID as the daily job.
- `btc-tqqq-hype` keeps its existing name and uses `--bitget-scope daily`
  at 08:00 HKT (00:00 UTC). HYPE can buy or sell back to target. Tuesday
  through Sunday, BTC can only exit to zero on a fresh SMA200 or trailing
  stop signal. The job uses completed UTC closes and never trades rTQQQ.
- `btc-tqqq-bitget-equity` runs at 09:30 and 09:40 in `America/New_York` on
  weekdays. The executor accepts decisions on the first regular Nasdaq session
  of the week. The second run reconciles the original ticket and can submit
  the remaining quantity once after a confirmed IOC cancellation.

Deploy an image that supports `--bitget-scope daily` before enabling the
daily command. Restore `--hype-only` before rolling back to an older image.
Flow B covers all three assets without enabling Flow A.

`BINANCE_MAX_*`, `WEBULL_MAX_*` and `BITGET_MAX_*` in `broker-config.yaml` are
safety ceilings, not target allocations. Review them before enabling live
trading.

The ExternalSecret uses the cluster's Infisical store to sync
BTC_TQQQ_GHCR_READ_TOKEN from the homelab project's prod environment at / into
ghcr-pull-secret. The Infisical credential is a classic GitHub PAT with
read:packages. Verify the ExternalSecret is Ready and the cluster can pull the
pinned digest before enabling the workload.

Binance credentials come from `BTC_TQQQ_BINANCE_API_KEY` and
`BTC_TQQQ_BINANCE_API_SECRET`. Telegram delivery uses the shared
`INFRA_TELEGRAM_BOT_TOKEN` and `INFRA_TELEGRAM_BOT_CHAT_ID` entries. Webull
credentials come from these Infisical keys through `btc-tqqq-webull`:

- `BTC_TQQQ_WEBULL_APP_KEY`
- `BTC_TQQQ_WEBULL_APP_SECRET`

`WEBULL_ACCOUNT_ID` is only needed when the credentials can see more than one
trading account. With a single account the job selects it automatically.

Bitget requires these Infisical keys:

- `BTC_TQQQ_BITGET_API_KEY`
- `BTC_TQQQ_BITGET_API_SECRET`
- `BTC_TQQQ_BITGET_API_PASSPHRASE`

`bitget-external-secret.yaml` maps those three keys to `BITGET_API_KEY`,
`BITGET_API_SECRET` and `BITGET_API_PASSPHRASE` in the `btc-tqqq-bitget`
Secret. Flow B runs in `live` mode. Keep `BITGET_MAX_ORDER_USD`,
`BITGET_MAX_SLEEVE_USD` and the weekly schedule under review.

## Trade ledger and report

`cloudflare-external-secret.yaml` mirrors the shared Cloudflare credentials
from Infisical into the `cloudflare-shared` Secret. The bot uses them for:

- D1 tables `btc_tqqq_orders`, `btc_tqqq_snapshots`, `btc_tqqq_cashflows`
- R2 objects under `btc-tqqq/latest/` (`report.html`, CSV and JSON)

The Bitget executor records live orders, daily equity and USDT deposits in
`/var/lib/btc-tqqq/bitget.sqlite3`. The `btc-tqqq-bitget-snapshot` CronJob runs
daily at 08:10 HKT and:

1. Sweeps idle spot USDT above `BITGET_SAVINGS_MIN_SPOT_USDT` into the
   highest-rate eligible flexible product in an init container. This one-way
   sweep never redeems existing principal and skips moves below
   `BITGET_SAVINGS_SWEEP_MIN_MOVE_USDT` (default 0.01).
2. Runs the full savings allocator in the mode set by
   `BITGET_SAVINGS_ALLOCATOR` (`live`).
3. Reads the final spot, flexible savings and both market prices after both
   savings operations complete.
4. Records the daily equity snapshot and syncs recent USDT deposits.
5. Mirrors the ledger to D1.
6. Generates a self-contained HTML report with total invested, equity, P&L,
   ROI, TWR, Sharpe, max drawdown, allocation, savings breakdown, entry/exit
   rules, trades and cashflows.
7. Uploads the report and CSV/JSON exports to R2 and prints a seven-day
   presigned report URL.

The sweep runs as an init container so it must complete before the main
snapshot container starts. The main container then runs the full allocator,
records the snapshot, and generates the report. This keeps the report and
ledger on the same post-settlement balances and avoids a separate trailing
sweep job.

The allocator only uses Bitget Simple Earn **flexible** USDT products with
`productLevel=normal`. Fixed-term, VIP, Shark Fin, Elite and all structured or
principal-at-risk products are excluded. Bitget's own auto-invest feature must
stay off; otherwise it can re-subscribe idle spot above a product's high-rate
cap and fight the allocator.

When Flow B needs cash to buy, it redeems only the shortfall from Bitget
flexible savings. Bitget returns flexible redemptions to the spot account; the
bot also supports a `p2p -> spot` transfer if a product credits funding
instead.

Verified builds on master in web3-frozen/btc-tqqq-signal submit image digest
updates as GitOps pull requests. GitHub merges the update after its checks
pass and Argo CD applies the new digest.

After Argo CD syncs the Application, verify signal output with a one-off Job.

```bash
kubectl -n btc-tqqq-signal create job --from=cronjob/btc-tqqq-signal btc-tqqq-signal-smoke
kubectl -n btc-tqqq-signal wait --for=condition=complete job/btc-tqqq-signal-smoke --timeout=600s
kubectl -n btc-tqqq-signal logs job/btc-tqqq-signal-smoke -c signals
```

Check Binance connectivity without creating an order:

```bash
kubectl -n btc-tqqq-signal create job --from=cronjob/btc-tqqq-binance \
  btc-tqqq-binance-probe --dry-run=client -o json \
  | jq '.spec.template.spec.containers[0].command = ["python", "-B", "-u", "/app/trade.py", "--brokers", "binance", "--probe", "--state-dir", "/var/lib/btc-tqqq"]' \
  | kubectl apply -f -
```

Check Bitget connectivity without creating an order:

```bash
kubectl -n btc-tqqq-signal create job --from=cronjob/btc-tqqq-bitget \
  btc-tqqq-bitget-probe --dry-run=client -o json \
  | jq '.spec.template.spec.containers[0].command = ["python", "-B", "-u", "/app/trade.py", "--brokers", "bitget", "--probe", "--state-dir", "/var/lib/btc-tqqq"]' \
  | kubectl apply -f -
```

### Hosted report

`report-server.yaml` runs a small read-only server that refreshes
`btc-tqqq/latest/report.html` from R2 every 60 seconds. The stable URL is
<https://btc-tqqq.dummysui.monster/>, restricted to `221.124.77.37/32` by the
`btc-tqqq-report-ip-allowlist` Traefik middleware. The daily snapshot job
overwrites the R2 object, so the URL does not change.
