# Quant Paper Trader (`quant-paper`)

24/7 Hyperliquid DEX ↔ Bitget USDT-Futures cross-venue funding/basis **paper-trading** daemon, Forward Logger v2 collector, and read-only real-time web dashboard.

- **Strictly PAPER-ONLY**: zero exchange API keys, zero signing secrets, zero real orders; HTTP dashboard rejects all non-`GET`/`HEAD` requests (`405`).
- **Private image**: `ghcr.io/web3-frozen/quant-study` pinned by immutable digest and pulled via shared `BTC_TQQQ_GHCR_READ_TOKEN`.
- **Persistence**: `5Gi` Longhorn PVC (`quant-paper-state`, `Prune=false,Delete=false`) storing forward snapshots, settled funding history, equity curve, trades, and atomic `state.json`.
- **Access control**: Traefik IP allowlist (`221.124.77.37/32`) + HTTPS & `CF-Connecting-IP` header match on `quant.<domain>`.
