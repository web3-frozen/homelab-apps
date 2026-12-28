# GameFi hourly market dashboard

Argo CD discovers this directory through the workloads ApplicationSet. Serve the
HKD board at the root and all eight 8591 market sections at `/?view=all`. These are
public asking prices and changes to labelled cumulative counters. They do not
establish realized proceeds, withdrawal eligibility or trade volume.

## Access and publishing

The existing Cloudflare Tunnel routes one hostname to Traefik. The existing
domain-replace plugin substitutes the base domain in both the route and the
server configuration. Match the HTTPS header and the operator address supplied
by Cloudflare and require Traefik's depth-one IP allowlist. The web server also
checks host, HTTPS and the same single IPv4 address. It only has a read-only
volume and serves fixed local assets and two read-only market API paths. Keep
the ClusterIP and the NetworkPolicy restricting inbound traffic to Traefik.

### Temporary synthetic connectivity test

The existing listener also accepts signed POST requests at exactly
`/api/lab-link` until 18:00 UTC on 28 December 2026 at the latest.
The same host, HTTPS and operator checks precede this code. There is no
new listener, cookie authentication, arbitrary upload, forwarding, command,
storage, screen or input access. The 560-byte maximum covers a fixed binary
request with ASCII fields for typed IDs, timestamps, digests and counters.
No messages are logged. This route serves no files or market data.

Only the pinned one-off Ed25519 controller may start a lease. A lease
allows 300 seconds, one challenge, one response and one acknowledgement.
An unbound guest can only get a wait status. The controller must obtain the
guest verification fingerprint from the matching protected workflow before
binding it. Both endpoints verify signatures again. Complete a synthetic
CPU echo before the model test. Independent bounded request
budgets separate empty polls from result reads and reserve capacity for
acknowledgement. A freshly signed retry with the same open request ID and
mode recovers the same lease without extending it. The controller may fetch
the same challenge or receipt again with a fresh signature. Its signed
confirmation clears the lease and closes the mailbox after model testing.
Allow at most one model lease and no new echo after a confirmed echo. The
four-start cap includes failed attempts. Process restart
discards all leases and receipts and requires another echo. The fixed UTC
cutoff survives restarts. Destroy the controller signer after the exercise.
Remove the route, server import, generated module and tests together when
retiring the code. No network or storage rollback is needed.

The collector and server share a single replica with a retained Longhorn claim.
The init container installs the locked Microsoft Playwright driver without
lifecycle scripts. Keep the lockfile, driver version and browser image digest
in sync. The GitOps renderer checks the exact driver version against the lockfile
and the rendered init and collector image tags. CI also checks the pinned
multi-architecture index digest against the MCR Noble tag. Both running
containers have read-only root filesystems. No service account token, user
credentials or external scheduler is required.

The first run starts on a new volume. A SQLite transaction on the claim records
the start before any requests. A restart waits until at least 60 minutes have
elapsed since the previous start. Failed attempts also
consume that slot. Firefox uses fresh, script-free contexts for fixed listing
URLs and at most three validated product IDs per sampled market. A challenge,
401, 403, 429 or 451 stops further navigation for that site for the batch.
Public rates and POE exchange quotes use bounded HTTPS requests.

Only normalized observations are saved. The collector retains up to 72 hours
of RO and Artale observations and the latest validated board. It atomically
renames a complete JSON file on the same filesystem. The initial readiness
probe needs a snapshot with at least one newly observed price. A failed
update preserves the last snapshot and its original timestamp.
Each market has its own freshness indicator and the page checks the local API
every 30 seconds. No browser refresh triggers collection.

## Gensokishi transactions

The third tab at `/?view=genso` shows completed USDT orders on Polygon.
Use `/?view=genso#125` to select Fire Dragon Callstone Shard or `#57` for
Ombre Fur. The 24 and 72 hour filters are relative to the finalized block
time shown on the page. Item selection, CSV generation and estimates run
in the browser. The service never receives calculator inputs and has no
game account, sign-in, wallet, signing or trading functionality.

The existing collector takes a separate rolling hourly lease in
`genso.sqlite` so a new installation can start without another 8591 request.
The first pass verifies Polygon chain 137 and the left edge of a 72 hour
window. It reads disjoint ranges of at most 1,000 blocks from the fixed
PublicNode Polygon RPC, using the listing and purchase-order event signatures
and contract addresses in `app/genso.mjs`. Later passes check the last
finalized block hash and read only the gap. A changed anchor requires a full
rebuild. Failed ranges, conflicting block hashes or conflicting copies of a
transaction hash and log index prevent publication. Identical repeats count
once. A complete window with zero USDT trades replaces the previous results
with an empty snapshot. The existing dashboard remains available
while Polygon bootstraps or is unavailable. The UI warns after 90 minutes.

Only settlement code 1 (six-decimal USDT) enters the snapshot. The ERC-1155
identifier is 1200000000000000000 + item number × 10000000. Names come from
a checked-in mapping verified against the public `uri(id)` metadata on
`0xa72815200ba44a2472b24ebe22e453e49904ec33`. Unmapped items use the
number. No marketplace API, cookies, or dynamically supplied URLs are used.
The atomic `genso.json` contains normalized records and an item-specific
recipient digest for deduplication. The protected `/api/genso` replaces
digests with per-item ordinals. Counts are addresses, not unique players.

Per-side medians use the gross total divided by quantity for each transaction.
HKD estimates use the CoinGecko USDT/HKD quote, retained for up to 24 hours
using wall time at collection and display. An expired or missing rate leaves
USDT visible. Estimates assume
10% in market fees, including the 2% posting fee for a first successful
listing. Paid R is a purchase cost with an editable reference rate, never
a cash-out price for earned R. Only items 89 and 125 show a default
10 R deposit per item. Extra export, minimum fees, relisting, gas and running
costs are entered separately for the lot. Unknown costs leave net earnings
blank. No observed price establishes an available bid or an hourly yield.

## Rollout and checks

For a Gensokishi-only rollback, revert the feature commit in this repository
and let GitOps roll out the previous workload. Keep the existing tunnel,
allowlist, PVC and 8591 collector in place. The previous workload ignores
`genso.json` and `genso.sqlite`. Verify `/` and `/api/market` still work from
the approved network.

The following steps apply only to initial installation or full retirement.
Keep any earlier scheduler paused before first start. Deploy the workload,
check readiness, then enable the matching tunnel hostname in the Pulumi repo.
Verify the approved connection can fetch the page and API without caching.
Other sources should get no application content. To roll back, first revert
the tunnel change, then revert the workload. Keep the PVC. Resume an earlier
collector only after the new one has stopped and the last hour has elapsed.

From the repository root, use Node 24 and kubectl with Kustomize support.

```sh
kubectl kustomize workloads/gamefi > /dev/null
node --test tests/gamefi.test.mjs tests/genso.test.mjs
python -m pytest -q tests/test_gamefi.py
```
