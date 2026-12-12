# Runbook: T3 Code on k3s (T3 Connect)

## What this deploys

A single T3 Code server in the `t3code` namespace. It has **no Ingress and no
public hostname**. The only network paths are:

- `kubectl port-forward` for first-run setup.
- Outbound T3 Connect (Cloudflare tunnel) for the Android/iOS app, desktop, and
  browser clients.

Storage is split by durability. Durable state stays on 2-replica Longhorn;
regenerable agent churn is on a 1-replica Longhorn volume so an fsync does not
wait for a network copy.

| PVC | Class | Mount(s) | Contents |
|---|---|---|---|
| `t3code-home` | `longhorn` (2 replicas) | `/home/t3` | SQLite state, `userdata`, provider credentials, agents/toolchains |
| `t3code-fast` | `longhorn-fast` (1 replica) | `/workspace`, `~/.cache`, `~/.npm`, `~/go/pkg`, `~/.t3/worktrees`, `~/.t3/scratch`, `~/.t3/caches`, `~/.t3/userdata/logs` | Checkouts and caches that Git, npm, Go, or T3 can rebuild |
| `t3code-services` | `longhorn` | `/var/lib/t3code/services` | Optional service identities/state |
| `t3code-workspace` | `longhorn` | unused | Pre-split `/workspace`; kept as a rollback copy |

The PVCs are annotated `Prune=false,Delete=false`, so removing the Argo CD
Application does not delete the data.

### Why the split

T3 Code's "overloaded: work waits on disk reads and writes" banner comes from
its own host-pressure check. It was accurate: every fsync on a 2-replica
Longhorn v1 volume is acknowledged by a second replica over the network.

Measured inside the pod before the split:

- 256 MiB write+fsync: **44 MB/s**
- 200 × 4 KiB fsync: **~2.6 s**
- cgroup `io.pressure` `full` `avg300`: **12–20%**

With the 1-replica fast volume: 194–711 MB/s (node dependent) and ~1.0 s for
the same 200 fsyncs. Durable writes still pay the replication cost, but the
high-frequency agent churn does not.

`longhorn-fast` uses `dataLocality: best-effort`, deliberately **not**
`strict-local` or `local-path`. Those add a PV node affinity: if the node is
drained or lost, the pod becomes unschedulable and T3 Code is down. With
best-effort the pod schedules anywhere; Longhorn attaches the remote replica
(measured ~12 s) and rebuilds a local replica automatically, so writes go back
to local speed without a manual step.

Check the layout:

```bash
kubectl -n t3code exec deploy/t3code -c t3code -- df -h /workspace /home/t3/.cache /home/t3/.t3/userdata/logs
kubectl -n t3code exec deploy/t3code -c t3code -- cat /sys/fs/cgroup/io.pressure
kubectl -n t3code get pvc t3code-fast -o jsonpath='{.spec.volumeName}{"\n"}' \
  | xargs -I{} kubectl -n longhorn-system get replicas.longhorn.io -l longhornvolume={}
```


## Secrets

Static credentials come from Infisical through the `t3code-secrets`
ExternalSecret (project `homelab`, environment `prod`, path `/`):

| Infisical key | Kubernetes key | Used for |
|---|---|---|
| `T3CODE_OPENCODE_API_KEY` | `OPENCODE_API_KEY` | Codex' `opencode-go` provider and OpenCode's provider key |
| `T3CODE_GITHUB_TOKEN` | `GH_TOKEN` | `gh`, git credential helper, agents |
| `T3CODE_SETUP_KEY` | `T3_SETUP_KEY` | Pinned setup-page key |
| `T3CODE_CODEX_AUTH_JSON` | `codex-auth.json` | Seed for `/home/t3/.t3/agents/.codex/auth.json` |
| `T3CODE_OPENCODE_AUTH_JSON` | `opencode-auth.json` | Seed for `/home/t3/.t3/agents/.local_share_opencode/auth.json` |
| `T3CODE_GH_HOSTS_YML` | `gh-hosts.yml` | Seed for `/home/t3/.t3/agents/.config_gh/hosts.yml` |
| `T3CODE_WIREPROXY_CONF` | `wireproxy.conf` | Userspace WireGuard config for the Codex egress proxy |

The `wireproxy` sidecar gives Codex a Finland egress without giving the pod
`NET_ADMIN` or `/dev/net/tun`. It listens on `127.0.0.1:8181`; the managed
policy points only the Codex provider at it (`HTTPS_PROXY`/`HTTP_PROXY`), so
T3 Connect, OpenCode, and the rest of the pod keep their direct egress.

Codex is pinned by the managed policy to the GPT Sol profile:

```text
-c model_provider=openai -c model=gpt-6.2-sol
```

This avoids the old failure where Codex sent `gpt-6.2-sol` to OpenCode Go.
For DeepSeek/GLM and other OpenCode models, use the **OpenCode** provider; use
`opencode/gpt-6.2-sol` there if you want GPT Sol without Codex/VPN.

The agent paths above are the real files under the persistent home volume.
`/home/t3/.codex`, `/home/t3/.local/share/opencode`, `/home/t3/.config/gh`, and
`/home/t3/.config/muse` are symlinks to those directories, so tools still use
the normal paths.

The `seed-secrets` init container copies Codex/gh auth only when the live file
is missing, so refreshed OAuth tokens on the PVC survive restarts. It always
rewrites the static `opencode` and `opencode-go` entries from
`OPENCODE_API_KEY`, so rotating that key in Infisical plus a pod restart is
enough.

### Muse Code

Muse installs through `T3_PREINSTALL=all`, which covers every managed agent
and toolchain in the image's catalogue. New agents added to a future image are
installed on the next start without a manifest change. Sign in from
**Setup → Agents → Muse Code → Sign in** using the Meta device code; the login
is written to `/home/t3/.t3/agents/.config_muse/auth.json` on `t3code-home`, so
it survives restarts without an Infisical entry. A `META_API_KEY` in the pod
environment is ignored — T3 strips it before launching Muse — so an API key must
be entered through Setup's Muse Code field (`muse auth set`) instead.

A login backup is optional. To make a lost volume recoverable, store the file
in Infisical as `T3CODE_MUSE_AUTH_JSON`, add a `muse-auth.json` entry to the
`t3code-secrets` ExternalSecret, and restart. `seed-secrets` copies it only when
the live file is missing, so refreshed credentials on the PVC win.

To rotate the OpenCode API key:

1. Replace `T3CODE_OPENCODE_API_KEY` in Infisical.
2. Wait for the hourly ExternalSecret refresh, or force one:
   `kubectl -n t3code annotate externalsecret t3code-secrets force-sync=$(date +%s) --overwrite`
3. `kubectl -n t3code rollout restart deploy/t3code`.

To rotate the WireGuard tunnel, replace `T3CODE_WIREPROXY_CONF` in Infisical
with a full wireproxy config containing `[Interface]`, `[Peer]`, and:

```ini
[http]
BindAddress = 127.0.0.1:8181
```

Then force the ExternalSecret sync and restart the deployment. Use only
`DNS = 1.1.1.1` (or another resolver that works through the tunnel); the
two-resolver list in the original WSL config caused wireproxy DNS timeouts.

A missing `OPENCODE_API_KEY` produces
`ERROR: Missing environment variable: 'OPENCODE_API_KEY'` from Codex when its
`opencode-go` model provider is selected. The key is now injected in the pod
environment and is not read from the old WSL2 auth file.

## Security defaults

- Managed policy, loaded from `/etc/t3code/policy.json`:
  - `requireConnectDeviceApproval` is **locked on**.
  - `previewTunnel` is **disabled**.
  - `telemetry` is **disabled**.
- `T3_SETUP_ACCEPT_T3_SESSIONS=0`: a paired browser still needs the setup key.
- `T3_PRINT_PAIRING_ON_START=0`: pairing credentials never go to the log.
- `T3_ALLOW_SUDO=0`.
- Non-root UID/GID 1000, no service-account token, no privileged mode.
- NetworkPolicy allows only DNS and public internet egress; private and
  link-local ranges are blocked. Add explicit rules if agents must reach a
  private gateway or internal Git server.

## Deploy

1. Add `workloads/t3code/` to `homelab-apps` and let the `workloads`
   ApplicationSet create the `t3code` Application. No `apps/t3code.yaml` is
   needed.
2. Wait for the first start. T3 installs every managed agent (including Muse
   Code) and the toolchains onto `t3code-home`:

   ```bash
   kubectl -n t3code get pods -w
   kubectl -n t3code logs deploy/t3code -f
   ```

3. Confirm the policy loaded:

   ```bash
   kubectl -n t3code exec deploy/t3code -- t3 policy show
   kubectl -n t3code exec deploy/t3code -- t3 policy check /etc/t3code/policy.json
   ```

   `t3 policy show` should report `requireConnectDeviceApproval` locked and
   `previewTunnel` disabled. If the policy is invalid, T3 refuses to start;
   remove the `policy` volume mount, restart, fix the ConfigMap, then re-add the
   mount.

## First-run setup

The setup console is only reachable through port-forward:

```bash
kubectl -n t3code port-forward svc/t3code 8080:80
```

Open `http://localhost:8080/__setup`. Get the generated setup key:

```bash
kubectl -n t3code exec deploy/t3code -- cat /home/t3/.t3/setup-key
```

If a `t3code-setup-key` Secret exists with key `T3_SETUP_KEY`, that value is
used instead of the generated file.

In the setup console:

1. **Access → T3 Connect → Set up** and sign in with the same T3 account used
   on the phone (GitHub).
2. Restart T3 Code so the link takes effect:

   ```bash
   kubectl -n t3code rollout restart deploy/t3code
   ```

3. Check the connection:

   ```bash
   kubectl -n t3code exec deploy/t3code -- t3 status
   kubectl -n t3code exec deploy/t3code -- t3 connect status
   ```

4. Sign in to the T3 Code Android app with the same account. The environment
   should appear. Because device approval is locked on, the first connection
   requires approval from the host:

   ```bash
   kubectl -n t3code exec deploy/t3code -- t3 auth connect-device list
   kubectl -n t3code exec deploy/t3code -- t3 auth connect-device approve <code>
   ```

5. Sign agents in from **Setup → Agents** (Claude/Codex/OpenCode/Muse), or from a
   shell:

   ```bash
   kubectl -n t3code exec -it deploy/t3code -- t3-login codex
   ```

## Verification

```bash
kubectl -n t3code get pods,pvc,svc,networkpolicy,configmap,cronjob
kubectl -n t3code get ingress                 # expected: none
kubectl -n t3code exec deploy/t3code -- t3-doctor
kubectl -n t3code exec deploy/t3code -- t3 auth connect-device list
kubectl -n t3code exec deploy/t3code -- t3 auth session list
```

Functional checks:

- Phone connects over Wi-Fi and mobile data.
- A new thread can run an agent and open a terminal.
- A second, unapproved device is rejected until approved.
- `kubectl -n t3code rollout restart deploy/t3code` keeps the PVC data and the
  phone reconnects.

## Operations

### Logs and restart

```bash
kubectl -n t3code logs deploy/t3code -f
kubectl -n t3code rollout restart deploy/t3code
```

### Resource sizing

The container requests `1` CPU / `3Gi` and limits `4` CPU / `7Gi`. The CPU
limit is the whole 4-vCPU worker; the request sets the CFS share under
contention, which matters because one pod runs agents, language servers, and
headless Chromium at the same time. The old `6Gi` limit was reached repeatedly
(`memory.events max` increasing) with page cache constantly reclaimed, so
`7Gi` leaves headroom for browser and build bursts. It stays below the
worker's ~9.7GiB total so the cgroup OOM killer should fire before the node
OOM killer; do not raise it near the node total.

Check the current pressure from inside the pod:

```bash
kubectl -n t3code exec deploy/t3code -- sh -c \
  'cat /sys/fs/cgroup/cpu.stat /sys/fs/cgroup/cpu.pressure /sys/fs/cgroup/memory.events'
```

If `nr_throttled` or `oom_kill` keeps increasing, or the worker shows sustained
CPU pressure with a high load average, move T3 Code to a larger node instead of
raising the limits further. The worker has no swap, so a limit above free
memory risks the node OOM killer rather than the container.

### Update the image

Renovate updates the pinned digest. To update manually, change the image
digest in `deployment.yaml`, merge, and let Argo CD roll the pod. The
`t3code-home` volume keeps agents, toolchains, credentials, and state.

T3 Code itself can also update from **Setup → Updates**; the image pins a
known-good T3 runtime, and the setup page rolls back a runtime that fails to
start.

### Automatic runtime updates

`t3code-auto-update` is a CronJob in this directory. It runs daily at **04:00
HKT** and updates T3 Code's own runtime on the `t3code-home` PVC; it does not
change the container image. The setup console still performs the update and
restarts the T3 server, so the Job only calls its authenticated
`/t3/update` API through the `t3code` Service. The setup key comes from the
existing `t3code-secrets` ExternalSecret (`T3_SETUP_KEY`). The NetworkPolicy
allows only the CronJob's pod to reach the setup console, and the Job's own
NetworkPolicy limits its egress to DNS and the T3 pod.

```bash
kubectl -n t3code get cronjob t3code-auto-update
kubectl -n t3code get jobs -l app=t3code-update
latest="$(kubectl -n t3code get jobs -l app=t3code-update \
  --sort-by=.metadata.creationTimestamp \
  -o jsonpath='{.items[*].metadata.name}' | awk '{print $NF}')"
if [ -n "$latest" ]; then
  kubectl -n t3code logs "job/$latest" --tail=100
else
  echo "No t3code-auto-update Job found yet." >&2
fi
```

To pause it through GitOps, set `spec.suspend: true` on the CronJob and merge.
To run it once outside the schedule:

```bash
kubectl -n t3code create job --from=cronjob/t3code-auto-update \
  t3code-auto-update-manual-$(date +%s)
```

The CronJob uses the same image digest as `deployment.yaml` so it has
`bash`, `curl` and `jq`; keep the two digests in sync when Renovate bumps the
server image. A manual **Setup → Updates** run and the CronJob share the same
runtime lock, so starting both is safe.

### Setup key

```bash
# Read the generated key:
kubectl -n t3code exec deploy/t3code -- cat /home/t3/.t3/setup-key

# Rotate the generated key (remove the file, then restart):
kubectl -n t3code exec deploy/t3code -- rm -f /home/t3/.t3/setup-key
kubectl -n t3code rollout restart deploy/t3code
```

To pin the key through GitOps, create a Secret named `t3code-setup-key` with
key `T3_SETUP_KEY`, ideally via External Secrets from Infisical. The Deployment
reads it if present; otherwise T3 generates the key file.

### Revoke devices and sessions

```bash
kubectl -n t3code exec deploy/t3code -- t3 auth connect-device list
kubectl -n t3code exec deploy/t3code -- t3 auth connect-device revoke <code>
kubectl -n t3code exec deploy/t3code -- t3 auth session list
kubectl -n t3code exec deploy/t3code -- t3 auth session revoke <id>
```

### Unlink T3 Connect

```bash
kubectl -n t3code exec deploy/t3code -- t3 connect unlink
```

Then remove the host from the T3 account if it is no longer needed.

## Storage migration and rollback

The fast volume was introduced with a one-shot copy, because the PVCs are RWO
and cannot be mounted by two pods on different nodes:

1. Disable auto-sync for the Argo CD Application and scale the Deployment to 0
   so the volumes detach.
2. Run a copy pod that mounts `t3code-home`, `t3code-workspace` and
   `t3code-fast`, then copy into the fast volume's subPath targets
   (`workspace`, `cache`, `npm`, `go-pkg`, `worktrees`, `scratch`, `t3-caches`,
   `logs`). The image has GNU tar but no rsync:
   `tar -C "$src" -cf - . | tar -C "$dst" -xf -`, then
   `chown -R 1000:1000 "$dst"`.
3. Apply the new Deployment, then re-enable auto-sync.

The pre-split directories are left in place on `t3code-home` and
`t3code-workspace`, so rolling back is just reverting the Deployment and
restarting. Once the fast layout has proven itself, delete the leftover
directories and the `t3code-workspace` PVC.

## Backup

Longhorn replicas are not backups. The repository already has a
`longhorn-system/homelab-offhost-s3` Secret for the off-host backup target.

Check whether a target is configured:

```bash
kubectl -n longhorn-system get setting backup-target
```

If it is empty, configure the Longhorn backup target, then create recurring
jobs for:

- `t3code-home` daily (credentials, SQLite, userdata, agent installs).
- `t3code-services` weekly (service identities/state).

`t3code-fast` holds only regenerable data (checkouts, package caches, worktrees,
scratch, logs) and is intentionally not backed up. `t3code-workspace` is the
pre-split `/workspace`; back it up until it is deleted, then drop it from the
schedule.

Keep at least 7 daily and 4 weekly backups, and test a restore into a scratch
namespace before relying on it.

## Troubleshooting

### Pod does not become Ready

```bash
kubectl -n t3code describe pod -l app=t3code
kubectl -n t3code logs deploy/t3code --tail=200
```

- First start can take 10–20 minutes while agents/toolchains install.
- If logs show permission errors on `/home/t3`, check that Longhorn honours
  `fsGroup: 1000`; as a last resort, add a root initContainer that chowns the
  volumes once.
- If T3 refuses to start after a policy change, temporarily remove the policy
  volume mount and restart.

### Port-forward does not open

```bash
kubectl -n t3code port-forward deploy/t3code 8080:8080
```

The NetworkPolicy allows the kube-system path used by port-forward. If the
cluster CNI still blocks it, temporarily add an ingress rule for the node or
kube-system, or run `t3 policy show`/`t3 status` directly with `kubectl exec`.

### T3 Connect stays offline

```bash
kubectl -n t3code exec deploy/t3code -- t3 connect status
kubectl -n t3code logs deploy/t3code --tail=200 | grep -i cloudflared
```

- Confirm the pod can reach public IPs (NetworkPolicy egress).
- cloudflared uses outbound TCP/UDP 7844. If UDP is blocked on the network,
  T3 falls back to HTTP/2 after repeated QUIC timeouts; if it does not, check
  the installed T3 version or allow UDP 7844.
- Confirm the host is still linked to the T3 account; re-run
  `t3-login connect` if needed.
- Check the environment descriptor the relay serves (this works from any
  machine, no pairing needed); `label` is the name clients display:

  ```bash
  curl -s https://<tunnel-name>.t3coderelay.com/.well-known/t3/environment | jq '{environmentId,label}'
  kubectl -n t3code exec deploy/t3code -- t3 connect status --json | jq .reachability
  ```

### Clients show `t3code-<hash>-<suffix>` and keep "reconnecting"

The environment label defaults to the host name, and in this Deployment the
host name is the generated pod name, so every `Recreate` rollout renames the
environment. Clients cache the last descriptor they saw, so they can keep
showing the previous pod name (and a reconnect banner) even though the server
is healthy.

The Deployment pins `T3CODE_ENVIRONMENT_LABEL`, so the label no longer follows
the pod name. To confirm the server side:

```bash
kubectl -n t3code exec deploy/t3code -- t3 connect status   # expect "reachable", 4 QUIC connections
kubectl -n t3code exec deploy/t3code -- t3 auth connect-device list
```

If a client still lists an old `t3code-<hash>-<suffix>` environment, its cached
record is stale: remove that environment in the client (or clear the app's
data) and pair it again with the same T3 account. Device approval is locked on,
so approving the re-paired device is a normal step.

### Phone is refused after approval was enabled

```bash
kubectl -n t3code exec deploy/t3code -- t3 auth connect-device list
```

Approve the pending device code from an already trusted device or the host CLI.

## Rollback

1. Revert the `workloads/t3code` directory or the PR. Argo CD prunes the
   Deployment, Service, ConfigMap, CronJob, and NetworkPolicy; the PVCs are
   retained by `Prune=false,Delete=false`.
2. Unlink T3 Connect and revoke devices/sessions before removing the host.
3. Delete the PVCs manually only after confirming the data is no longer needed.
