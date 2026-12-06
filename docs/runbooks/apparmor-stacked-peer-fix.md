# AppArmor stacked-peer fix for Ubuntu 26.04 kernels

## Symptom

.NET containers randomly abort with exit 139. The kernel log shows:

```text
traps: .NET TP Worker[...] general protection fault ip:... error:0 in libc.so.6[289a2,...]
audit: apparmor="DENIED" operation="signal" ... signal=rtmin+2 peer="cri-containerd.apparmor.d//&unconfined"
```

This affected `k3s-worker-4` on Ubuntu 26.04 / kernel `7.0.0-43`, and caused
the `Render and server-side validate` job to fail during `Set up job`.

## Root cause

Ubuntu 26.04 kernels `7.0.0-42` through `7.0.0-44` convert an unprivileged
profile change into a stacked label:

```text
cri-containerd.apparmor.d//&unconfined (enforce)
```

The containerd default AppArmor profile only allows `signal` and `ptrace` to
the plain `cri-containerd.apparmor.d` name. The .NET runtime uses `tgkill` with
`SIGRTMIN+2` to suspend threads during GC; that call returns `EACCES`, and the
runtime aborts with a general protection fault in libc.

This is fixed upstream in
[containerd PR #14487](https://github.com/containerd/containerd/pull/14487).
`k3s v1.37.2+k3s1` and `v1.37.3-rc1+k3s1` still pin containerd
`v2.3.7-k3s1`, which does not include the fix.

## Apply

Run this on each affected node, as root:

```bash
sudo bash scripts/fix-apparmor-stacked-peer.sh
```

The script installs:

- `/etc/apparmor.d/cri-containerd.apparmor.d`: containerd's default profile
  plus the two stacked-peer rules from PR #14487.
- `/etc/systemd/system/cri-containerd-apparmor-stacked-peer-fix.service`:
  loads the profile after `apparmor.service` and before `k3s-agent.service`, so
  containerd sees the profile already loaded and keeps it.

## Verify

```bash
sudo aa-status | grep cri-containerd
```

The profile must be loaded. Then run a minimal container test on the affected
node. A process carrying the stacked label should be able to signal its own
thread with `SIGRTMIN+2`:

```text
cri-containerd.apparmor.d//&unconfined (enforce)
tgkill(tid=..., SIGRTMIN+2): ret=0 errno=0 (Success)
```

Before the fix the same call returns `EACCES`.

Finally, trigger `Render and server-side validate` on this runner and confirm
the job reaches its normal steps instead of ending in `Set up job` with exit
139.

## Remove the workaround

Remove the local profile and unit once k3s ships containerd PR #14487 (or a
fixed Ubuntu kernel that no longer stacks the profile):

```bash
sudo systemctl disable --now cri-containerd-apparmor-stacked-peer-fix.service
sudo rm -f /etc/systemd/system/cri-containerd-apparmor-stacked-peer-fix.service
sudo rm -f /etc/apparmor.d/cri-containerd.apparmor.d
sudo systemctl daemon-reload
```

Do not reboot into `7.0.0-44` as a fix; it is also affected. `7.0.0-38` and
older kernels are known-good, but pinning the kernel is a broader change.
