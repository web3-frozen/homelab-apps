# GameFi hourly market dashboard

Argo CD discovers this directory through the workloads ApplicationSet. Serve the
HKD board at the root and all eight market sections at `/?view=all`. These are
public asking prices and changes to labelled cumulative counters. They do not
establish realized proceeds, withdrawal eligibility or trade volume.

## Temporary connectivity test

From 21:00 until 22:00 Hong Kong time on 26 December 2026, the four read-only
dashboard paths also accept other Cloudflare visitors over HTTPS. The server
enforces the fixed UTC deadline on each request, including after restarts.
The original operator route retains priority. The lower-priority test route
cannot access additional paths or trigger collection. Revert this change to
remove the temporary route and setting after testing, or to end the test early.

## Access and publishing

The existing Cloudflare Tunnel routes one hostname to Traefik. The existing
domain-replace plugin substitutes the base domain in both the route and the
server configuration. Match the HTTPS header and the operator address supplied
by Cloudflare and require Traefik's depth-one IP allowlist. The web server also
checks host, HTTPS and the same single IPv4 address. It only has a read-only
volume and serves four fixed paths. There is no upload route. Keep the
ClusterIP and the NetworkPolicy restricting inbound traffic to Traefik.

The collector and server share a single replica with a retained Longhorn claim.
The init container installs the locked Microsoft Playwright driver without
lifecycle scripts. Keep the lockfile, driver version and browser image digest
in sync. Both running containers have read-only root filesystems. No service
account token, user credentials or external scheduler is required.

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

## Rollout and checks

Keep any earlier scheduler paused before first start. Deploy the workload,
check readiness, then enable the matching tunnel hostname in the Pulumi repo.
Verify the approved connection can fetch the page and API without caching.
Other sources should get no application content. To roll back, first revert
the tunnel change, then revert the workload. Keep the PVC. Resume an earlier
collector only after the new one has stopped and the last hour has elapsed.

From the repository root, use Node 24 and kubectl with Kustomize support.

```sh
kubectl kustomize workloads/gamefi > /dev/null
node --test tests/gamefi.test.mjs
python -m pytest -q tests/test_gamefi.py
```
