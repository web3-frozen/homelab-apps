# TriCompact Paper (`tri-compact-paper`)

24/7 zero-HYPE, no-weekday-parameter three-pillar paper-trading microservice (Hyperliquid DEX + Bitget CEX) with a read-only real-time dashboard.

- **Source**: `web3-frozen/tri-compact-paper` (private GHCR image pinned by digest, pulled via shared `BTC_TQQQ_GHCR_READ_TOKEN`).
- **Strictly paper-only**: zero API keys, zero signing, zero real orders. HTTP dashboard rejects non-`GET`/`HEAD` requests with `405`.
- **Strategies**: `TriCompact_Disp` (primary) and `TriCompact_Raw` (shadow), each on Hyperliquid (`HL_PIT20_NOHYPE`, 19 live coins, 0% HYPE) and Bitget (`BN_PIT20_EOS` mapped, 18 live coins), $2,000 paper capital per book, start date 2026-12-25 UTC, daily decision at 08:00 UTC.
- **Persistence**: 2Gi Longhorn PVC (`tri-compact-paper-state`, `Prune=false,Delete=false`) mounted at `/var/lib/tricompact` for market-data caches, paper state, equity/trade CSVs and logs.
- **Access control**: Traefik IP allowlist (`221.124.77.37/32`) + HTTPS and `CF-Connecting-IP` header match on `tri-compact.<domain>` (`https://tri-compact.dummysui.monster`).
- **Endpoints**: `/` (HTML, 60 s auto-refresh), `/api/overview`, `/healthz`, `/readyz`, `/metrics` (Prometheus gauges), all GET/HEAD only.

## Shield v3 rollout

The single replica uses `Recreate` and keeps the existing claim. This upgrade requires the existing state file and all four paper books. An empty volume stops at initialization to prevent accidentally resetting paper capital. The old writer could stop between a CSV append and the state save. The init container checks the latest equity timestamps and per-book trade counts against the closed v1 checkpoint. A discrepancy stops startup and leaves the original records intact for reconciliation. It also checks available space for the outstanding copy and reserves 16 MiB plus twice the checkpoint size for new writes. Before the application first upgrades a schema 1 ledger, the init container copies the state file and all ledger CSVs to a content-addressed `backups/pre-schema-2-*` directory on the same PVC. An interrupted copy resumes from a verified prefix. A mismatch stops the upgrade. A schema 2 restart skips the backup step. This copy protects against an upgrade error. Loss of the PVC also loses the copy.

For recovery, first stop the writer and preserve the current ledger. Verify the selected backup against its `SHA256SUMS`. Restore the complete matching state directory together with the prior image, then check all four paper books and the last funding timestamps before resuming. Restoring a pre-upgrade snapshot omits any later paper activity.

The ServiceMonitor scrapes the internal service every 30 seconds. Kubernetes checks `/healthz` for the HTTP service and worker heartbeat so the dashboard stays available during market data outages. To confirm the paper engine is current, check `/readyz` and both venue risk timestamps after rollout. A live process can still be waiting for fresh prices or funding reports. The existing dashboard access policy and notification routes are unchanged.
