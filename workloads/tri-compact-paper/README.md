# TriCompact Paper (`tri-compact-paper`)

24/7 zero-HYPE, no-weekday-parameter three-pillar paper-trading microservice (Hyperliquid DEX + Bitget CEX) with a read-only real-time dashboard.

- **Source**: `web3-frozen/tri-compact-paper` (private GHCR image pinned by digest, pulled via shared `BTC_TQQQ_GHCR_READ_TOKEN`).
- **Strictly paper-only**: zero API keys, zero signing, zero real orders. HTTP dashboard rejects non-`GET`/`HEAD` requests with `405`.
- **Strategies**: `TriCompact_Disp` (primary) and `TriCompact_Raw` (shadow), each on Hyperliquid (`HL_PIT20_NOHYPE`, 19 live coins, 0% HYPE) and Bitget (`BN_PIT20_EOS` mapped, 18 live coins), $2,000 paper capital per book, start date 2026-12-25 UTC, daily decision at 08:00 UTC.
- **Persistence**: 2Gi Longhorn PVC (`tri-compact-paper-state`, `Prune=false,Delete=false`) mounted at `/var/lib/tricompact` for market-data caches, paper state, equity/trade CSVs and logs.
- **Access control**: Traefik IP allowlist (`221.124.77.37/32`) + HTTPS and `CF-Connecting-IP` header match on `tri-compact.<domain>` (`https://tri-compact.dummysui.monster`).
- **Endpoints**: `/` (HTML, 60 s auto-refresh), `/api/overview`, `/healthz`, `/readyz`, `/metrics` (Prometheus gauges), all GET/HEAD only.
