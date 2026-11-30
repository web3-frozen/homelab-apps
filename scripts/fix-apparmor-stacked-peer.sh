#!/usr/bin/env bash
set -euo pipefail

# Backport the containerd AppArmor profile fix from
# https://github.com/containerd/containerd/pull/14487.
#
# Ubuntu 26.04 kernels 7.0.0-42 through 7.0.0-44 convert runc's profile change
# into a stack (cri-containerd.apparmor.d//&unconfined).  The default containerd
# profile only allows signals and ptrace to the plain profile name, so .NET
# cannot suspend its own threads for GC and dies with a GPF in libc.

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "run as root" >&2
  exit 1
fi

if ! command -v apparmor_parser >/dev/null 2>&1; then
  echo "apparmor_parser is required" >&2
  exit 1
fi

if ! systemctl list-unit-files k3s-agent.service >/dev/null 2>&1; then
  echo "k3s-agent.service is required" >&2
  exit 1
fi

profile_path=/etc/apparmor.d/cri-containerd.apparmor.d
unit_path=/etc/systemd/system/cri-containerd-apparmor-stacked-peer-fix.service

cat > "$profile_path" <<'PROFILE'
abi <abi/3.0>,

#include <tunables/global>

# Local backport of containerd PR #14487. Remove this file and the
# cri-containerd-apparmor-stacked-peer-fix.service unit once k3s ships a
# containerd version that includes the fix.
profile cri-containerd.apparmor.d flags=(attach_disconnected,mediate_deleted) {
  #include <abstractions/base>

  network,
  # Disallow AF_ALG (Linux kernel crypto API); see https://copy.fail/
  deny network alg,
  # Disallow AF_VSOCK to prevent host/guest communication.
  deny network vsock,
  capability,
  file,
  umount,
  # Host (privileged) processes may send signals to container processes.
  signal (receive) peer=unconfined,
  # runc may send signals to container processes.
  signal (receive) peer=runc,
  # crun may send signals to container processes.
  signal (receive) peer=crun,
  # Manager may send signals to container processes.
  signal (receive) peer=unconfined,
  # Container processes may send signals amongst themselves.
  signal (send,receive) peer=cri-containerd.apparmor.d,
  # With kernel.apparmor_restrict_unprivileged_unconfined=1, an unprivileged
  # profile change is converted to stacking, producing
  # "cri-containerd.apparmor.d//&unconfined". Allow signals to peers with
  # this stacked label as well.
  signal (send,receive) peer=cri-containerd.apparmor.d//&unconfined,

  deny @{PROC}/* w,   # deny write for all files directly in /proc (not in a subdir)
  # deny write to files not in /proc/<number>/** or /proc/sys/**
  deny @{PROC}/{[^1-9/],[^1-9/][^0-9/],[^1-9s/][^0-9y/][^0-9s/],[^1-9/][^0-9/][^0-9/][^0-9/]*}/** w,
  deny @{PROC}/sys/[^k]** w,  # deny /proc/sys except /proc/sys/k* (effectively /proc/sys/kernel)
  deny @{PROC}/sys/kernel/{?,??,[^s][^h][^m]**} w,  # deny everything except shm* in /proc/sys/kernel/
  deny @{PROC}/sysrq-trigger rwklx,
  deny @{PROC}/kcore rwklx,

  deny mount,

  deny /sys/[^f]*/** wklx,
  deny /sys/f[^s]*/** wklx,
  deny /sys/fs/[^c]*/** wklx,
  deny /sys/fs/c[^g]*/** wklx,
  deny /sys/fs/cg[^r]*/** wklx,
  deny /sys/firmware/** rwklx,
  deny /sys/devices/virtual/powercap/** rwklx,
  deny /sys/kernel/security/** rwklx,

  # allow processes within the container to trace each other,
  # provided all other LSM and yama setting allow it.
  ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d,
  # Same stacked-label peer as the signal rule above.
  ptrace (trace,tracedby,read,readby) peer=cri-containerd.apparmor.d//&unconfined,
}
PROFILE

cat > "$unit_path" <<'UNIT'
[Unit]
Description=Load containerd AppArmor profile with stacked-peer signal support
Documentation=https://github.com/containerd/containerd/pull/14487
After=apparmor.service
Before=k3s-agent.service
ConditionPathExists=/etc/apparmor.d/cri-containerd.apparmor.d

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/apparmor_parser -r -T -W /etc/apparmor.d/cri-containerd.apparmor.d

[Install]
WantedBy=multi-user.target
UNIT

chmod 0644 "$profile_path" "$unit_path"
apparmor_parser -Q -T -W "$profile_path"
systemctl daemon-reload
systemctl enable cri-containerd-apparmor-stacked-peer-fix.service
systemctl restart cri-containerd-apparmor-stacked-peer-fix.service

echo "Installed and loaded the containerd stacked-peer AppArmor profile."
echo "Verify with: sudo aa-status | grep cri-containerd"
