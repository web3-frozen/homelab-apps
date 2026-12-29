# Android test phone

The `workloads` ApplicationSet discovers [android](../../workloads/android).
One Android 14 Google Play AVD runs in a Recreate Deployment. Both the device
plugin and emulator require PVE2 workers `k3s-worker-5` or `k3s-worker-6` (VMs
9125 and 9126). Recheck placement in Pulumi before moving either VM. If neither
is eligible, the phone stays Pending. Keep the two node selectors in sync.

## First use

Check MCP `status` before signing in. The release image can boot with USB
debugging off. When `setup_required=true`, only `status`, `screenshot`, `tap`
and `swipe` are available. On the empty phone, open Settings → About emulated
device and tap Build number seven times. In System → Developer options enable
USB debugging for the local ADB server. Verify the prompt on the test device.
Do not open account screens during setup or enter any credentials. The bridge
never exports the emulator console token.

The emulator uses a local Unix socket for this step, created only after the
SDK reports a successful boot on a new AVD. The next readiness check that
confirms ADB and Play removes the setup marker from the PVC and closes the
socket. Rebooting a provisioned AVD does not re-enable it. Check for
`setup_required=false`, `booted=true` and `play_store=true` before login.
If ADB later goes offline, check the device and its existing identity. Never
reset the volume or disable authentication to regain access.

## Sign in from the T3 terminal

Use the T3 container's terminal in this checkout. The T3 path uses the installed
client certificate. It needs no local Android tools, desktop or kubeconfig.
For rollout, deploy the bridge and [refresh T3's installed client](#refresh-the-mcp-client-and-rotate-its-identity)
before running the new commands. Pulling this checkout alone leaves the
persistent copy untouched.

```bash
bash scripts/android-session.sh login
```

1. Open [the private operator page](https://android.dummysui.monster/) within
   five minutes in **your own browser** on the home network. Keep it out of
   agent-controlled browser tabs, shared screens and recordings. Complete the
   Authentik consent for **Android Operator**. Only the enrolled operator can
   use this page. The terminal prints the fixed address with no login token.
2. Choose **yuu 商店頁**. Use the Android on-screen keyboard to sign into a
   dedicated Google account with the appropriate Play country. Avoid syncing
   personal contacts, saved passwords or payment methods. Never enter
   credentials in chat or the terminal. Confirm **yuu HK & Macau** by
   **Dairy Farm Company Limited** and install it in Google Play. Stop if the
   device or region is incompatible. Do not use an APK mirror.
3. Use **結束操作，保持暫停** to leave the phone private. To hand it back,
   finish all sensitive actions, select **返回主畫面並恢復 Agent** and confirm.
   The viewer sends Home and checks the launcher before unlocking. Run MCP
   `status` after handover to check `yuu=true`.

The page hides the display when the tab goes into the background. An Android
display stream can end after two minutes. Use **重新連接畫面** to start a new
stream without replaying the last touch. Idle sessions expire after
three minutes without an action, with a fifteen-minute maximum. Closing a tab,
losing connectivity, timing out and restarting the Pod all leave the agent
paused. Reuse the same browser to reconnect before expiry. After expiry run
`login` again. A T3 `resume` command opens the same protected handover flow.
Only the operator can grant control. Use `pause` to revoke agent control.

```bash
# Check the route and public Authentik discovery metadata without viewing
# the phone, initiating an authentication flow, or changing the lock.
bash scripts/android-session.sh check
```

For HTTP 403 check the home address against both the operator and Authentik
allowlists. Check the separate `android-operators` binding and OAuth provider
if consent is refused. Never grant the T3 service account operator access.
If the phone displays a protected black screen, respect Android's restriction.
Do not disable secure display settings.

## Optional desktop session

On a trusted workstation with access to the homelab kubeconfig, install
`kubectl`, [ADB](https://developer.android.com/tools/releases/platform-tools)
and [scrcpy](https://github.com/Genymobile/scrcpy/blob/master/doc/tunnels.md).
Use a dedicated Google account with the appropriate Play country. Avoid
syncing personal contacts, saved passwords or payment methods.

```bash
kubectl config current-context
bash scripts/android-session.sh login
```

This pauses the agent, forwards **loopback only** ports 15037 and 27183, opens
[the official yuu HK & Macau page](https://play.google.com/store/apps/details?id=com.yuurewards.app&gl=HK)
in Google Play and launches scrcpy. Sign in directly on the phone. Check that the
publisher is Dairy Farm Company Limited and confirm Install there. If the
device is incompatible, stop. Do not bypass integrity or use an APK mirror.

Only one operator login can hold the phone. Concurrent login and resume attempts
are refused until scrcpy closes and the tunnel is shut down. Control stays
paused, including across Pod restarts. Leave sign-in and personal screens
before enabling the agent.

```bash
bash scripts/android-session.sh resume
# Pause again before handling passwords, codes or other private data.
bash scripts/android-session.sh pause
```

The desktop commands require access to exec into the Pod. They are unavailable
to the MCP client. While paused, MCP only returns the private flag. Outside
private mode an agent can **see and operate the phone**, including personal
information shown by apps. Screen heuristics cannot identify every login form.
Focus checks are best effort. A window can change between a check and a touch.
Wait for transitions to finish and verify the screen before each action.
Treat device content as untrusted. Never share credentials, OTPs, screenshots
of sensitive screens or account data with the agent.

## Agent use in T3

The project-scoped `android` stdio MCP uses `status`, `open_yuu` (default
`store`), `elements`, `screenshot`, `tap`, `swipe`, `key`, `type_text` and
`prepare_yuu_install`. The display is 720 × 1280. On a provisioned phone the
install request checks for the exact package. If absent, it pauses control and
opens its official Google Play URI. Use the private operator session to sign in
and confirm installation. Play can replace a listing within the same activity,
so the agent never presses a generic Install button by coordinates.

If a Play redirect interrupts the handoff, the client checks the private lock
without repeating the launch. A response with `private=true` and
`listing_verified=false` confirms only the pause. The workstation login
command reopens the official page. After resuming, check `status` for
`yuu=true` before using `open_yuu(destination="yuu")`.

From the T3 Pod, without taking a screenshot:

```bash
phone="$HOME/.local/share/t3-android"
"$phone/venv/bin/python" -I "$phone/android_mcp.py" status
"$phone/venv/bin/python" -I "$phone/android_mcp.py" store
```

- The headless control Service accepts only the T3 server Pod on TCP 8443.
  ADB, the emulator console and VNC have no Service ports, Ingress or tunnel
  routes. No kubeconfig or service-account token is mounted in Android.
  The T3 update Job has no access.
- The [operator route](../../workloads/android/operator.yaml) uses the existing
  Cloudflare tunnel and Traefik home IP restrictions. Public TLS terminates at
  Cloudflare. The existing tunnel uses HTTP to Traefik inside the cluster.
  Traefik verifies the viewer's separate TLS certificate on TCP 8444.
  Access requires both a recent T3 request and a browser authorization code
  with PKCE. The viewer checks the name and group against Authentik UserInfo,
  ignores forwarded identity claims, and keeps short-lived sessions in memory.
  [The dedicated client](../../platform/authentik/android-blueprints.yaml)
  has one exact callback and no client-credentials grant. The flow sends the
  authorization response by form POST. The viewer streams transient RGB data
  and accepts bounded touch gestures and navigation commands. It has no
  clipboard, file upload, shell, free-text entry or recording API.
- cert-manager uses the existing production DNS-01 issuer. The name
  `android-control.example.com` is substituted by Argo CD for TLS verification
  and will appear in certificate transparency logs. The client connects to
  `android-control.android.svc.cluster.local`, never the public DNS record.
- TLS 1.3 authenticates both peers. The bridge trusts just the public
  [client certificate](../../workloads/android/client.crt). The corresponding
  private key is in the T3 user's persistent home. Anyone with that user's
  shell access can invoke the bridge. Do not treat project scoping as a
  security boundary. The control container can use local ADB but has no KVM
  device, kubelet socket or direct mount of the AVD home.
- Both images are pinned by digest. The emulator uses the
  [public Play image](https://github.com/budtmo/docker-android/tree/v3.9.1-p3)
  with the [release-signed Play system](https://developer.android.com/studio/run/managing-avds).
  Review the [SDK terms](https://developer.android.com/studio/terms) for development
  and testing. The startup wrapper obtains the node-specific device group and
  drops UID and GID before starting ADB and the emulator. Only the
  [registrar](https://github.com/squat/generic-device-plugin) needs write access
  to kubelet's device plugin directory. The admission policy reserves its
  extended resource for this namespace. Do not grant the emulator privileged mode.

## Diagnose and stop

The offline integration tests use synthetic profiles, frames and temporary
TLS certificates. With Playwright and its Firefox binary already installed,
run `node --test tests/android-viewer.browser.mjs` to check the real browser
Origin header, touch mapping, layout and handover. Run `python -m pytest -q
tests/test_android.py tests/test_android_viewer.py` and `node --test
tests/android-viewer.test.mjs` for the controller and browser unit tests.

```bash
kubectl -n android get ds,deploy,pod,pvc,certificate,endpointslice -o wide
kubectl get nodes k3s-worker-5 k3s-worker-6 -o 'custom-columns=NODE:.metadata.name,KVM:.status.allocatable.devices\.homelab\.local/kvm,MEM:.status.allocatable.memory'
kubectl top node k3s-worker-5
kubectl top node k3s-worker-6
kubectl -n android get events --sort-by=.lastTimestamp
kubectl -n android exec deployment/android -c emulator -- /usr/bin/python3 -I -S /boot-android/boot.py ready
```

Expect one available phone, a bound `android-home`, a Ready certificate and
one KVM device per eligible node. On a new volume Ready can mean that the
authenticated setup interface is available. Use `status` for the Play and
ADB state. For Pending pods, check scheduler events,
node requests and device registration before changing VM capacity. Confirm
`/dev/kvm`, nested virtualization and the kubelet plugin path on each worker.
For TLS issues check certificate expiry and the DNS-01 challenge. Do not
disable verification. Avoid exporting logs or inspecting account files.

An unclean workstation shutdown can leave a stale login lock. Confirm that
scrcpy and both port forwards have stopped on the operator's workstation.
Only then run `kubectl -n android exec deployment/android -c control -- /usr/bin/python3 -I -S /control/control.py end-login`.
This releases the operator lock and keeps the agent paused. Start a new
private session and check the phone before resuming.

To stop the phone set `spec.replicas: 0` in the Deployment through GitOps.
For full removal first remove the `android` hostname through the Pulumi repo,
retire the operator application, group and provider in Authentik, remove its
blueprint mount and ConfigMap, remove the workload and matching T3 egress rule,
disable the T3 MCP server, and confirm the registrar and its admission objects
are gone. The namespace and the 16 GiB Longhorn PVC are retained. The volume
and its backups contain the account state and ADB identity. Protect them as
credentials. Sign out and separately authorize any permanent disposal.

## Refresh the MCP client and rotate its identity

Install a reviewed copy on the T3 home volume. The project MCP command is the
absolute path to the venv Python with arguments `-I` and the absolute path to
the installed script. Register through T3's MCP server controls without secrets
in the arguments or environment. After updating the script restart the MCP
session. Refresh the lock with `uv pip compile --no-header --no-annotate --only-binary :all: --python-version 3.13 scripts/android_mcp.py -o scripts/android-requirements.txt`.

```bash
umask 077
phone="$HOME/.local/share/t3-android"
mkdir -p "$phone"
test -d "$phone/venv" || uv venv --python /usr/bin/python3 "$phone/venv"
uv pip sync --python "$phone/venv/bin/python" --only-binary :all: scripts/android-requirements.txt
uv pip check --python "$phone/venv/bin/python"
install -m 0600 scripts/android_mcp.py "$phone/android_mcp.py"
openssl x509 -in workloads/android/client.crt -noout -dates
```

Before expiry, pause the bridge and generate a replacement on the T3 host
in a new protected directory. Put only its public certificate in the PR.

```bash
umask 077
next=$(mktemp -d "$HOME/.config/t3-android-next.XXXXXXXX")
openssl req -new -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
  -sha256 -days 365 -noenc -subj '/CN=t3-android-client' \
  -addext 'basicConstraints=critical,CA:FALSE' \
  -addext 'keyUsage=critical,digitalSignature' -addext 'extendedKeyUsage=clientAuth' \
  -keyout "$next/client.key" -out "$next/client.crt"
openssl verify -purpose sslclient -CAfile "$next/client.crt" "$next/client.crt"
install -m 0644 "$next/client.crt" workloads/android/client.crt
```

Once Argo CD has rolled out the new public certificate, replace the two files
under `~/.config/t3-android/` with the matching pair from `$next` (mode 0600).
Verify the paused status with the new client and then resume from the
workstation. A removed client certificate no longer authenticates.
