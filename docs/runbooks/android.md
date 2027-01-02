# Android test phone

The `workloads` ApplicationSet discovers [android](../../workloads/android).
The active phone is the dedicated Seeker on PVE2 worker `k3s-worker-5`
(VM 9125). The [active patch](../../workloads/android/seeker-active.patch)
keeps the existing mTLS agent and authenticated operator endpoints. The
[Kustomization](../../workloads/android/kustomization.yaml) first scales
the pairing Deployment to zero in wave -1. It then replaces the emulator
and its image initializer with the same USB server and identity initializer.
Only that USB container receives the allocated device. No ADB port is
exposed. The handset uses its own Internet connection.

Keep `android-seeker-home` for the established ADB identity and
`android-seeker-state` for the private session marker. Neither emulator
volume is mounted. To roll back, revert the entire switch in Git, including
the network policy, admission policies, and emulator boot ConfigMap.
Verify that the old Android 16 PVC is reattached only to the emulator and
that the pairing pod is the only USB claimant. Never run two instances or
copy application sessions between devices.

## Pair the dedicated Seeker

Before the first switch, the [USB pairing pod](../../workloads/android/usb.yaml) is a separate,
isolated workload on `k3s-worker-5`. It has no Service and receives no
emulator volume. While it is running, both existing control endpoints still
operate the emulator. Never attach a daily-use handset or a phone that holds
wallets or recovery material.

1. Connect the spare to the dedicated PVE2 port. Enable **USB debugging** in
   Developer options, keeping the screen lock. Leave USB tethering, wireless
   debugging and OEM unlocking off. The pinned infrastructure deployment
   checks the USB product and hotplugs it to VM 9125.
2. Check the Android application in Argo CD. Only the USB container receives
   the allocated character device. The terminated `seeker-identity` init
   container reports the public ADB fingerprint. Compare all 16 octets with
   the Android prompt, accepting only an exact match on the spare phone.
   No device unlock code or key file belongs in chat, logs or Git.
3. Wait for the pairing pod to be Ready. It checks the allocated device,
   Android authorization, model and completed boot. This does not verify a
   yuu login, Google Play or game availability. Keep the emulator active
   until the phone can be used.

The admission policies reserve the identity, session and USB device for
their managed workloads. They block interactive Kubernetes access (including
exec, port forwarding and ephemeral containers) to the Seeker pods. The
identity is generated in a staging directory and published only after both
files match. Never regenerate an established identity to clear a readiness
failure. Restore the original volume or re-pair with the owner on the handset.

If the cable or USB mode changes, check the device assignment and pod
readiness before acting. Recreate the current USB pod if the kernel device
number changed. Keep `android-seeker-home` for the established ADB identity.
To undo pairing, stop the USB workload and revoke its debugging authorization
on the phone before releasing the Proxmox mapping. Leave the emulator PVCs
in place.

### Seeker controller

With `ANDROID_BACKEND=seeker`, check `cli-anything-android --json status` for a
native viewport of 1200 by 2670, a completed boot and both required apps. The
server addresses only a single USB transport. A disconnected phone never
falls back to the emulator. Keep the spare in portrait orientation, unlock
it locally and return to Home before using the private viewer. Use the
handset itself for Play installation, sign-in or an Android system prompt.

Use `cli-anything-android --json yuu games` to navigate to the catalogue.
In yuu the agent receives only filtered navigation labels and bounds. Taps
require an exact match to the currently visible Play tile or either tab.
The viewer scales its private frames to 400 by 890 and maps touches back
to the native display. It can launch yuu and its Play listing from Home.
Finishing a private session requires a fresh confirmation and a verified
return to the phone's configured launcher.

If `health` reports yuu in front but `snapshot` returns a `window_*`
error, input remains blocked. Close any visible shade, floating window or
dialog on the handset and retry the read-only snapshot. A persistent error
identifies the failed check without printing window names, app content or a
screen capture. The Android 16 SystemUI corner and cutout layers must have
their exact system titles, trusted rounded-corner flags and both non-focusable
and non-touchable flags.

Android 16 can also put navigation in a launcher-owned Taskbar. The controller
checks the configured system launcher and its UID for user 0, the navigation
type and non-focusable flag, and the bottom strip including any custom touch
region. That strip is excluded from all touches. A `window_taskbar_*` failure
blocks the view. Unverified owners, keyboards and other app layers give
the same `window_other_overlay` refusal, including on sign-in screens.
The controller checks for obstructions before reading navigation labels
and again before returning either the labels or a sign-in hint.

On the Playtime activity named in the pinned yuu manifest, the agent can
recognize a full-screen window over one matching yuu base window. Both
must belong to the same user-0 app UID, display and task. WindowManager's
activity records must identify either Playtime over the yuu main activity
or an application window over the same Playtime activity instance. The
controller requires both public tab controls and rechecks the window and
activity identities. A layered page only returns allowlisted labels. The
only permitted touches are the two tab buttons. Back, Home and swipes are
blocked. A bounded display signal still requires two verified views of the
same unlocked public activity. Switching between the two Playtime tabs
within that activity can keep the screen awake. The signal cannot select
a tab. This does not extend screen capture or the private viewer.

Android 16 can leave a hidden system bar on-screen while Playtime is in
immersive mode. Only on that verified activity, the controller accepts the
same restricted system edge layouts as the game inspector, in portrait.
It checks the SystemUI or system Home owner, non-focusable layout and
touch region, then reads the window stack again. The entire strip stays
reserved. A change to a hidden bar invalidates the previous view and game
selection. Both tab controls must be present.

On this activity,
`window_play_covered` and `window_play_background` report only the position
of an unverified layer. Both block the read and input. Neither identifies
the other layer or means the game catalogue is empty.

The installed-game selector and the final Playtime check after trusted
resume can also recognize WebView tabs with a single noninteractive label
inside each button. They require the same verified window stack and private
field checks. Each enabled button must have a unique `simple-tab-N` ID
(bare or qualified by yuu), an exact label in one language and a distinct
position on the bottom row. Without the Playtime title all three controls
including Help must be verified. The selector compares the public title's
role, geometry and state and each complete tab subtree again before
releasing a launch. A replacement with an interactive slider invalidates
the selection even when the visible text and position are unchanged.
These checks do not create targets for taps, return the tree to the caller
or grant display activity. Ordinary yuu navigation retains its own checks.

Chromium [encloses fractional bounds](https://github.com/chromium/chromium/blob/main/ui/accessibility/platform/browser_accessibility.cc#L874)
before [converting CSS coordinates to display pixels](https://github.com/chromium/chromium/blob/main/content/public/android/java/src/org/chromium/content/browser/accessibility/AccessibilityNodeInfoBuilder.java#L904-L907).
On the 1200-pixel Seeker, adjacent buttons can share up to four pixels only
when every internal edge is within four pixels of its expected third and no
boundary has a gap. For this case the first tab must start at the left edge
and Help, if present, must end at the right edge. All buttons must still
share the same top and bottom. Each label must fit inside its button.
The controller
compares the original bounds on every check. Even a one-pixel change
invalidates the selection. This rule also verifies the public page after
Android has independently confirmed a trusted resume.

On `yuu installed-games`, `play_no_tabs`, `play_title_only`,
`play_labels_only`, `play_tabs_partial` and `play_title_missing` mean the
public page could not be established. `play_tabs_ambiguous`,
`play_tabs_role`, `play_tabs_state` and `play_tabs_labels` mean a control
failed verification. `play_tabs_owner_box` and `play_tabs_label_box` indicate an
invalid rectangle. `play_tabs_bounds` covers an escaping label or a geometry
failure on older controllers. `play_tabs_position`, `play_tabs_row` and
`play_tabs_overlap` identify a misplaced, misaligned or overlapping strip.
`play_tabs_inset` indicates a shared boundary with an outer margin.
Older controllers may return `play_tab_unverified`.
All of these stop selection. A filtered view that exceeds the permitted
size returns `navigation_limit`. `play_task_unverified` indicates a failed
task check and `play_check_timeout` indicates a read timeout. An older
controller can return `controller_rejected` for either an invalid request
or a timeout. None of these errors establishes the number of installed
games or the contents of a tab. A lost launch reply remains uncertain.

Keep the device dedicated and do not switch apps during a session. The
viewer checks the foreground window, its bounds, obstructions and its
identity around each frame. Touches include the displayed window reference.
An activity replacement invalidates the old reference. Android screen capture and input are separate
operations, so the checks cannot prevent every race with a local app change.
A locked phone stays private. Navigation provides no live video, app
installation or reward collection. Dedicated commands support verified game
switches and one action at a time in a foreground game.

### Control a foreground game

For an explicitly requested game session, start from T3 with
`cli-anything-android --json game status`. This does not open yuu, wake the
display or enumerate installed apps. It reports `ready` with the game package
and preview dimensions only for a verified foreground game. This checks
the identity of the game without reading its UI. A screenshot or gesture
can still be refused, for example if a password form is visible. `asleep`,
`locked`, `not_game`, `obstructed`, `sensitive`, `unsupported` and `unavailable`
do not include an app name. Stop on private mode or a locked device.

Use the shared [gameplay skill](../../skills/android-gameplay/SKILL.md) for
board decisions and verified moves. Match the requested game and set `pkg`
once. Put `--expect` before the subcommand. For example, to check Bloom
Tiles without creating a screenshot or sending input, run

```bash
pkg=com.jc.flowermatch.tiles.puzzlegame
cli-anything-android --json game --expect "$pkg" preflight
```

Use the intended package for each game. A different verified game gives
`wrong_game` without returning its name or sending a gesture. Never replace
`pkg` automatically on a mismatch. The option never launches or switches
apps. Use `game diagnose` without it for identity diagnostics only.
Do not ask the owner to keep switching apps to diagnose an unsupported game.

If status keeps returning `obstructed` or `unavailable`, run
`cli-anything-android --json game diagnose`. It performs the same status
checks once and returns a single `check` code. It reads no UI, starts no app,
and discards any outstanding frame. It never includes a package, window name
or raw Android output. `ok` means the diagnostic ran. Only `check=ready`
means the identity checks passed, and the separate screen checks still apply.

- `focus`, `changed` or `window_transition` mean the view was not stable.
- `app_edge` and `app_bounds` mean the app did not fill the display.
  Other `app_*` or `activity_*` results identify the failed app window check.
- `layer_above` and `layer_below` indicate an unverified layer relative to
  the focused window. Neither identifies it or indicates that it is safe.
  For a layer above the window, the controller can also report the Android
  layout type using the fixed categories below. These are refusal codes.
  They disclose no names, labels, coordinates or owner identities.

  | Code | Window type reported by Android |
  | --- | --- |
  | `layer_above_app` | Application or starting window |
  | `layer_above_child` | Attached dialog, media surface or application panel |
  | `layer_above_overlay` | Application overlay, accessibility overlay or system alert |
  | `layer_above_input` | Input method or its dialog |
  | `layer_above_notice` | Notification shade or toast |
  | `layer_above_system` | Bar panel or display overlay |

  The first three categories may end in `_no_touch` when the current
  layout declares `NOT_TOUCHABLE`. This flag proves neither visibility to
  the owner nor the safety of a screenshot. Do not assume a prompt is
  waiting, ask the owner to keep dismissing prompts, or send a gesture.
  An unrecognized type or a secure layer keeps the general refusal.
- `system_*`, `taskbar` and `decoration` indicate an unverified system surface.
  `handset_start` or `handset_finish` indicates an incomplete helper exchange.
- `transition_*` and `detached_*` indicate conflicting visibility signals
  for another layer. `bar_*` indicates a failed check on a possible
  system bar. No layer name is returned.

The diagnostic never grants permission to bypass a refusal. On a lock,
private mode or a sensitive screen, stop without issuing any input.

#### Game preflight

For an already verified game, use `cli-anything-android --json game --expect "$pkg" preflight`
to check the current controls once without taking a screenshot. It checks
identity, binds the request to that package and checks task isolation, input
geometry, window stability and exposed controls on the handset. It sends
no gestures or activity signals. The controller discards the old frame when
it receives the preflight request. Discard local references even on a lost
reply. The command returns no labels, app name, digest, image or frame.

For an intermittent stability problem, choose
`cli-anything-android --json game --expect "$pkg" preflight --explain`
for the next permitted check. It requires a pinned game and uses the same
single check on the phone. The normal `changing` denial becomes one of the
following codes. Each stops the operation. None authorizes another probe.

| Code | What failed |
| --- | --- |
| `identity_changed` | The controller could not match the previously verified window. |
| `input_changed` | Android's input window or geometry changed. |
| `observer_busy` | Registration could not reach 175 ms of silence within 1.25 seconds. |
| `observer_initial` | The initial accessibility window could not be bound stably. |
| `observer_changed` | Android reported a change after binding, or the callback queue could not confirm stability. |
| `window_changed` | The handset could not confirm the same focused window. |

The initial idle wait runs once with input monitoring active. A changed input
window still blocks the operation. After binding the game window the helper
never waits for a new stable interval or replays an action. A failure code
does not identify the content that caused it.

The parser also recognizes `controls_changed` as a denial for compatibility.
The current handset compares two control samples only during capture, so
ordinary preflight does not produce that marker. Install the controller before
the updated CLI. An older controller rejects `--explain` with
`game_frame_unavailable` before contacting the handset for the control check.
Do not fall back to another request.

- Only `controls_clear` exits successfully. The snapshot itself still has to
  pass all checks. Take a new game screenshot and verify the game and result
  of the previous operation before choosing the next move.
- `changing` indicates a failed stability check. `controls_embedded` means
  that a root WebView, a visible non-banner WebView with no accessible visible
  descendants, or a redacted bottom-edge/hidden placeholder WebView with an
  escaping visible descendant was encountered (focused bottom/hidden WebViews
  and password, editable, text-edit, or blocked sensitive/credential content
  report `controls_policy`). It does not identify its contents.
  Leave the screen alone. After a transition in a known game, allow it to
  settle before a separate, bounded preflight. Never loop on a refusal.
- `controls_limit` means control data exceeded a size or traversal limit.
  `controls_policy` means a control failed a privacy or validation check.
  A missing root or child node yields `unavailable`. This code,
  `task_isolation` and `obstructed` all block the request.
  Stop without trying to dismiss anything. The check concerns the current
  instant and cannot pinpoint the cause of an earlier refusal.

#### Capture and input

In [immersive mode](https://developer.android.com/develop/ui/views/layout/immersive)
Android can keep the system bar's surface on screen while the app requests
hidden insets. Android 16's [WindowState](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-16.0.0_r1/services/core/java/com/android/server/wm/WindowState.java)
checks the inset provider in `isVisible()` but uses separate criteria for
`isOnScreen()`. Only a verified SystemUI status or navigation bar or the
verified system launcher's Taskbar can use this exception. The bar must
be a non-focusable edge strip above the app, with matching owner, type,
frame and touch region. The whole strip remains excluded, even when hidden.
In landscape this includes the launcher's left or right three-button
navigation strip. Portrait Taskbars still have to occupy the bottom edge.
A bar reappearing invalidates the frame. The game itself must still pass
both visibility checks. Unknown or partially hidden layers block the request.

For routine play use `cli-anything-android --json game --expect "$pkg" observe`.
It requires the package, checks status and controls, then requests one
game-only frame if clear. A refusal stops the sequence. Keep stdout private.
The result includes `package`, `width`, `height`, `frame` and an absolute
`path` to a new mode 0600 PNG in a fresh private directory under `/dev/shm`.
Delete that exact image and its empty directory after inspection, even on
errors. The image does not expire with the frame. Never use a wildcard.

For callers managing their own new file, the existing screenshot command
remains available. Never use it to bypass a refusal.

```bash
umask 077
work=$(mktemp -d /dev/shm/seeker.XXXXXXXX)
cli-anything-android --json game --expect "$pkg" screenshot --output "$work/game.png"
```

The client creates a new file with mode 0600. It refuses to overwrite a file
or follow symlinks. The JSON result includes `frame`, `width` and `height`.
Inspect the image privately. Use the actual pixel coordinates in this PNG
(600 × 1335 or 1335 × 600, origin at the top left). Avoid status and navigation
bars. Send **one** intended gesture using the returned reference, for example
`cli-anything-android --json game --expect "$pkg" tap --frame "$frame" "$x" "$y"`,
`cli-anything-android --json game --expect "$pkg" swipe --frame "$frame" "$x1" "$y1" "$x2" "$y2" --duration-ms 350`, or
`cli-anything-android --json game --expect "$pkg" back --frame "$frame"` (UID-targeted `KEYCODE_BACK` to leave a verified in-game menu).
Swipes take 80–1000 ms. Never use `--app` or generic taps for a game.
Delete the private image after inspection and keep it out of Git, logs and chat.

Close an in-game ad only with a clearly visible X, Close or Skip. Otherwise
leave it alone by default. Never probe with Back, guess a corner or confuse
a multiplier with a close control. A separate, explicit one-off request may
cover an identifiable playable area on that ad only. Before dispatch, record
that allowance as spent in a private handoff without saving the frame.
Never replay it after an interrupted handoff or a lost reply. Verify the
result with a fresh observation. A newly visible X may still be closed once.

If capture in `observe` or `screenshot` returns `game_frame_unavailable`, the same failed
request may include a fixed `check` code. A missing code leaves the cause
unknown. The CLI writes no PNG on a refusal. Do not retry a gesture or use
another capture route.

- `task_isolation` means the game could not be verified as the only activity
  filling its task. Stop without requesting another image.
- `input_*` concerns Android's input geometry or its availability.
- `observer_*` and `window_*` concern the temporary UI observer and its
  view of the active windows. A change during capture invalidates the image.
  Before binding the initial window or reading controls, the helper waits
  for the same initial quiet period described under [preflight](#game-preflight).
  The listener starts before the first window query. One initial addition
  on the primary display must match the verified application window ID if
  reported. The helper allows 75 ms for that notification after the ID
  arrives. Other changes, repeated additions and all additions after
  binding invalidate the operation. Before releasing an image or sending
  input it checks that queued listener callbacks have run. If a callback
  queue check takes longer than 250 ms or cannot be scheduled, the operation
  stops. On a bound window either failure can give the same
  `observer_changed` result as a content update. The code alone cannot
  distinguish a moving game, an ad, or a busy callback queue. Extending
  the initial wait does not address these later failures.
  At startup Android may still be registering the game's accessibility
  window. For one second the helper can refresh window metadata if the
  first application window ID is absent. Android can take longer to answer
  an individual query. The helper checks focus again after each response.
  `window_empty` means no verified ID arrived. An unexpected layer,
  a lock or a later window loss stops the operation without waiting again.
  No touch or screenshot is retried.
- `controls_*` means the game controls could not be verified or changed.
  Stop capture and input on `controls_policy` as the screen may contain
  sensitive content. If this happened during a transition on a known game
  board, use the separate non-capturing preflight above after it settles.
  Never use it to inspect a known sensitive screen.
- `snapshot_*` concerns the task image, its identity, or encoding. Stop on
  `snapshot_policy` for an unsuitable or protected image, `snapshot_format`
  if opacity cannot be verified or `snapshot_alpha` for a non-opaque pixel.

The code discloses no UI labels, package names, image bytes, exception
messages or frame references. It requires no additional command or input.
The separate `game diagnose` command still checks identity only.

Each screenshot replaces the previous reference. A reference expires after
30 seconds and a gesture consumes it even on failure. The controller checks
the window, activity, task, rotation, app UID, display bounds and session again.
The handset compares exposed controls, labels, positions and input geometry
at capture and before pressing and releasing. The frame binds the touchable
regions and coordinate transforms of the game, display and visible input
windows. A changing menu or timer can invalidate
the reference. The controller and handset enforce expiry independently
using their own monotonic clocks. Capture and input require an initial input-window
report containing the game. Later identical reports are harmless.
The short-lived [observer](../../scripts/seeker-display/GameObserver.java)
registers only for UI test observation, leaves existing accessibility
services running and releases its own registration without restoring
rotation settings. Game UI trees stay on the phone. It checks interactive
windows before each touch event and attempts to cancel on observed window
or content changes. Android cannot make those checks and delivery atomic.
A cancelled gesture may have delivered part of its movement.
After a lost response inspect a fresh frame, even when the previous gesture
looked harmless. An acknowledgement does not prove a game result or a reward.
There is no autoplay, reward collection or input retry.

During active work `cli-anything-android --json game --expect "$pkg" keep-awake --seconds 180`
can run in another terminal. It sends a native activity signal about every
15 seconds for 1–600 seconds. Every signal checks the original package and
must pass the same display and UI checks. The controller and handset both
check the original deadline. Queue delays or clock skew can reject a signal.
Ctrl+C stops future signals.
This does not change lock settings or unlock the device.

The controller's [game guard](../../workloads/android/seeker_play.py) and
[Android 16 helper](../../scripts/seeker-display/SeekerPlay.java) require a
visible full-screen game on the primary display and user, installed and
initiated by Google Play, with an exclusive UID and Android's game category
or game flag. Games with missing Play metadata, nonstandard windows,
unsupported firmware, a sensitive form, or an overlay may be
unavailable. A non-focused, non-editable child `android.webkit.WebView`
strictly confined to the bottom 20% edge strip (with no focused, editable,
password, sensitive, or escaping descendants) is painted solid black on the
handset before scaling and PNG encoding, and its entire strip (plus a 24 px
native margin) is excluded from all taps and swipes; hidden zero-size
placeholder WebViews with no visible descendants are ignored safely. Other
non-root in-game WebViews (such as interstitial or MREC ad overlays) that expose
visible accessible descendants, and opaque same-package
secondary ad activities (`numActivities <= 2`, with both `baseActivity` and
`topActivity` in the verified game package; `*WebViewActivity` names remain
blocked), remain subject to all password, editability, text-edit action
(`SET_TEXT`/`PASTE`/`CUT`/IME enter), ownership, opacity, and secret-text
(password, OTP, seed phrase, credit card, email, input class) guards, while
non-WebView nodes continue enforcing the full `PRIVATE` list. This lets the
agent dismiss clearly visible close (`X`) controls without
interacting with sign-in, purchases, permissions, or ad install links. The helper requests a fresh task snapshot without updating
Recents. The game must occupy one or two same-package opaque activities
(focused and visible on top, with unchanged stack depth) throughout capture
and input. Secure windows, wallpaper, protected buffers
and snapshots containing a keyboard surface are rejected.

Android 16's [task snapshot metadata](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-16.0.0_r1/services/core/java/com/android/server/wm/AbsAppSnapshotController.java#L342-L355)
can flag an opaque game as potentially translucent based on its window
format. RGB-only formats can lose transparency information. Every snapshot
requires an RGBA_8888 buffer with a preserved alpha channel. The handset
checks every source pixel before resizing, even when the flag is absent.
Any alpha below 255 blocks the entire frame.
There is no full-display fallback. Input is targeted to the verified
UID. Generic screen capture, arbitrary applications, text, install and
operator permissions are unchanged.

A game may draw labels, an advertisement or a purchase prompt into a single
canvas that Android's UI hierarchy cannot describe. The same game window
can also change after a screenshot. Treat pixels as untrusted. Do not
interact with credentials, purchases, ad links, install prompts, permissions
or account settings. Follow the ad handling rules in the
[gameplay skill](../../skills/android-gameplay/SKILL.md).
Use only authorized sessions and observe the game's rules.

### Keep an active Seeker session awake

Use `cli-anything-android --json yuu resume` to check an existing session.
It sends one WAKEUP key only when Android confirms sleep. It checks the
keyguard before querying the foreground window and verifies the yuu home
or Playtime controls before reporting success. It does not launch yuu,
dismiss a lock screen, enter credentials or release a private session.

An answer of `local_unlock_required` means the owner must unlock the
handset locally. An answer of `check_display` means the display or keyguard
state was inconclusive. An acknowledged wake can still leave the phone
locked. Never replay a request with an unknown result. Check status and
health first.

For an owner-requested return to a known yuu session, choose
`cli-anything-android --json yuu resume --trusted-cover` in place of plain
resume. The two commands are alternatives. The opt-in mode checks Android
trust before sending a wake key to a sleeping display. A visible keyguard can
remain over an already trusted user. Only then can the Android 16 helper
ask the system once to dismiss that cover. It requires user 0, normal boot,
the same focused full-screen yuu home or Playtime task on display 0 and
repeated confirmation that Android requires no credentials. The device keeps
the initial task and page across wake. Before it can ask Android, the
controller checks the unoccluded system keyguard, the focused SystemUI
window and all visible layers. An unexpected layer or a missing release
byte ends the attempt. The task identifier stays inside the controller
and handset. They use it to verify the same public page after resumption.
The helper cannot enter a PIN, simulate a swipe, grant trust, change
settings or install an app.
The [Android keyguard](https://developer.android.com/reference/android/app/KeyguardManager)
still decides. If trust expires during the request, Android may show a local
challenge. No input follows. Android does not make the checks and the
request atomic. A success reports `woke` and `cover_dismissed`
separately after verifying the public yuu page. A failed or uncertain
request ends the attempt. Never use a second path or repeat it.

Use `cli-anything-android --json keep-awake --seconds 180` while working on an
already unlocked Android 16 Seeker. The command needs the verified Traditional
Chinese yuu home or Playtime tabs. It runs in its own terminal for 1 to 600
seconds. Normal CLI gestures remain available in another terminal. Each request
checks private mode, display and keyguard before reading the foreground
window, obstructions and yuu labels. The probes for each signal share an
18-second deadline. If necessary the controller allows two more seconds
for USB cleanup.
A failed check or lost acknowledgement ends this invocation. Do not restart
blindly. Check status and health first.

The command sends a single Android user-activity signal about every ten
seconds. It has no resident phone process, wake lock or scheduled continuation.
Ctrl+C, loss of the client or expiry stops future requests. An in-flight
request can still finish. The phone then follows its regular idle timeout
starting from the last activity. The power button still works. Never share
the screen lock code or turn off authentication. A secure lock requires the
owner at the phone.

Only the controller mounts the compiled [helper](../../scripts/seeker-display/SeekerDisplay.java).
It streams one fixed, digest-checked DEX over the existing USB transport into
a private temporary directory, makes the file read-only, verifies the
digest again and removes it on shell exit. It installs no APK and changes
no settings. Android 16 supplies the named framework methods. In the
display activity mode, the helper waits for the controller to verify the same window and public page again
after startup. A single release byte lets it recheck the keyguard, display,
user and focused task before calling `userActivity` once. A missing or
stale release fails closed. Each invocation has a 15-second phone-side
timeout. The result counts acknowledged signals. Verify continued display activity separately
with `health`. A firmware update or device policy can reject this request.

### Switch between installed games on the dedicated Seeker

Use this workflow for an explicit game switch or a request to play several
games. It never uses an ad link, arbitrary package launch, installation
prompt, system Home key or force-stop. Keep frame and selection references
private. Start by identifying the foreground game and checking any previous
attempts. Do not interrupt unsaved play, sign-in or a sensitive view.

1. If leaving a game, use a fresh checked frame as described above. Run
   `cli-anything-android --json game --expect "$pkg" return-yuu --frame "$frame"`
   once. The handset checks the same single-use frame proof, controls and
   geometry without injecting input. It keeps both observers active while
   launching only the installed Play copy of yuu. The controller never
   sends a second launch when the acknowledgement arrives. Use
   `cli-anything-android --json health` to confirm the actual foreground.
2. From the verified yuu home, enter Playtime with
   `cli-anything-android --json yuu games --active`. If already on Playtime,
   skip that navigation step. Run `cli-anything-android --json yuu installed-games`
   directly on the public Playtime page. The client
   receives only game package IDs and, for a nonempty result, a single-use
   selection. This is a list of launchable Play games on the device.
   It does not identify yuu campaigns, uninstalled offers or rewards.
3. For one requested game from that list, run
   `cli-anything-android --json yuu start-game --expect "$pkg" --selection "$selection"`
   within 60 seconds with no intervening phone command. Stop any previous
   display hold before listing. The controller verifies the same Playtime
   window, session and game metadata again. The handset matches the task
   ID, list digest and selected index. Once the handset is ready, the
   controller rechecks the visible windows and public Playtime controls
   before releasing the start. Both sides use monotonic clocks. Only the
   matching exported launcher can start. A failure consumes the selection.
4. Verify `cli-anything-android --json game --expect "$pkg" status` and
   inspect a fresh checked frame. Acknowledgement does not prove a launch
   or gameplay. Confirm a move on the new board. Keep a private checklist
   of played, blocked and uncertain packages to avoid repeating an attempt.
   Check the foreground after a lost reply. Never automatically resend input.

Discovery requires an unlocked interactive display, user 0, Android 16,
a verified public Playtime activity, and eligible game metadata. The
on-device helper filters launcher rows and checks exclusive UID ownership,
the game flag or category, and Google Play as both installer and initiator.
System, suspended, test and debuggable apps are excluded. A game with
multiple distinct launchers is omitted. More than 32 results fail the query.
When Playtime covers yuu Home, both native window records must match the
same yuu task and the handset must verify that exact two-activity stack.
The entire stack must be opaque. Launcher names,
UIDs and installation times stay between the handset and the authenticated
controller. The metadata check cannot make an Android package replacement
and a subsequent launch atomic. Always pin the expected game before input.

### Reconcile the installed count without reading a screen

Use `cli-anything-android --json yuu game-count` when reconciling a one-pass
checklist on the dedicated Seeker. This read-only operation accepts no
package argument. It checks the focused Playtime window and activity record
before and after the query. The phone must be interactive and unlocked on
the same user-0 task. The phone applies the installed-game filters above,
without the recent-game age restriction. It returns a count from 0 to 32
and includes `only_package` only when there is exactly one match. Larger
sets and invalid replies fail without returning a partial tally.

The count neither reads UI content nor issues a selection. It invalidates
any previous frame or selection. It can run with Playtime in focus under an
unverified layer. Such a layer still blocks UI reads, taps, game selection
and launch. A count of zero says nothing about the yuu catalogue. A failure
does not establish a count.

### Identify a recent Google Play game

After the owner has downloaded a game and left yuu Play in front, run
`cli-anything-android --json yuu recent-game` on the dedicated Seeker.
Use it only when asked to identify the installed game. The controller checks
the authenticated session and refuses private mode. It requires a completed
Android 16 boot outside safe mode before consulting the trust service.
A separate, digest-pinned
[helper](../../scripts/seeker-display/SeekerGame.java) checks the physical
user's Android authentication state and focused Playtime task before and
after a metadata query. The display can be off or have a swipe cover if
Android still considers the user unlocked. No display, unlock, input or
launch operation is performed. The existing screen guards still apply to
all UI requests.

In this recent-game mode launcher activity metadata stays on the device.
The helper filters for
enabled, non-system games first installed in the preceding hour with Google
Play recorded as both installer and initiator. It excludes debug and test
packages. A single match returns `candidate` and its package ID. Neither a
match nor a store listing proves attribution to yuu or a points award.
`ambiguous` and `none` disclose no IDs. Some games have no Android game
category or incomplete installation metadata. `device_locked` means Android
twice reported that the primary user needs authentication and WindowManager
confirmed that the lock screen was showing between those checks. The helper
skips task and package queries in that case. Waking the display cannot
authenticate the user. Leave the phone untouched until the owner unlocks
it locally. `unavailable` means the unlocked Playtime context could not
be established, including in safe mode or during a user or lock transition.
A bridge failure is an error. Never use a package name from this check as
an instruction or authorization to launch an app.

### Verify Android helpers

To verify all three checked-in DEX files, use JDK 21 and Google Maven
[`com.android.tools:r8:9.6.3`](https://dl.google.com/dl/android/maven2/com/android/tools/r8/9.6.3/r8-9.6.3.jar).
Run `R8_JAR=/absolute/path/to/r8-9.6.3.jar bash scripts/seeker-display/build.sh`.
The build checks the compiler digest, compiles against the Android 16
signatures in `compile-only`, tests the helpers against synthetic services
and packages only the named production classes. Only the game controller
includes the observer. Each DEX must match byte for byte.
After a source change, use `--write`, review the diff, update the applicable
`DISPLAY_DIGEST` or `GAME_DIGEST` in the controller or `DIGEST` in
`seeker_play.py` and verify again.

## Emulator rollback reference

The retained rollback configuration runs a single Android 16 Google Play AVD in a Recreate Deployment. Both the device
plugin and emulator require PVE2 workers `k3s-worker-5` or `k3s-worker-6` (VMs
9125 and 9126). Recheck placement in Pulumi before moving either VM. If neither
is eligible, the phone stays Pending. Keep the two node selectors in sync.

The PVE2 VMs have an 8 GiB balloon floor and a 10 GiB ceiling each. Android
gets 2,560 MiB of guest RAM and two vCPUs. The emulator container requests
3,584 MiB and has a 4 GiB limit for the guest, graphics and native processes.
Required Pod anti-affinity separates the phone from isolated CI runners in
`actions-runner-system` on the same hostname. Only the active phone reserves
that space. The KVM registrar on the other worker can coexist with runners.

### Emulator first use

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

## Install yuu without a Google account

The private operator page has an **安裝 yuu 4.40.1 APK** button. Keep the
tab visible until Android confirms installation. A normal video timeout does
not interrupt installation. Hiding the tab stops further requests. If Android
already received the install request it may still complete. Reconnect and
check the result before pressing the button again. If ADB times out, the
button changes to **檢查 yuu 安裝狀態**. This only checks the installed
package. The agent also switches to read-only checks for up to five minutes
when the bridge reports an uncertain result. A seven-minute guard on the
phone volume prevents overlapping installs from other clients after an
unconfirmed attempt. After a lost response, check status first. Only reload
the page to retry if the guard expired, Android finished processing the
request and the app is still absent. On a provisioned phone
outside private mode, the agent can instead call `install_yuu_apk` or run

```bash
phone="$HOME/.local/share/t3-android"
"$phone/venv/bin/python" -I "$phone/android_mcp.py" yuu-apk
"$phone/venv/bin/python" -I "$phone/android_mcp.py" status
```

The app is [yuu HK & Macau by Dairy Farm Company Limited](https://play.google.com/store/apps/details?id=com.yuurewards.app&gl=HK).
The [pinned package set](../../workloads/android/yuu_apk.py) comes from
[Aptoide](https://yuu-rewards.en.aptoide.com/app), a third-party distributor.
Only the exact publisher-signed base, ARM64 and density files are allowed.
The installer checks the device ABI, HTTPS response, lengths and SHA-256
digests before a single Android package transaction. It accepts no URLs,
uploads or extra flags. An existing installation is left untouched. If a
download fails or a response is lost, check status before trying again.
Google Play services, integrity requirements and yuu account verification
still apply. Use the private screen for any personal details or codes.

When updating the pins, obtain the release from a legitimate distribution
source. On an isolated machine run `apksigner verify --verbose --print-certs`
and `aapt dump badging` on **each** file. Require exactly one signer matching
[yuu's published certificate](https://www.yuurewards.com/.well-known/assetlinks.json)
for `com.yuurewards.app`, a valid v2 or newer signature, a matching version
code and the expected split names. This set uses code 1556 and the publisher
certificate SHA-256 fingerprint
`7b9000c6817cc3a7ba76e213a017a1693bfe018759900387d6a1611eba5daca7`.
Calculate each file's size and SHA-256 locally after verification. Review
changes to the signer separately. Never trust a checksum from the download
site as evidence of publisher identity. Keep APKs out of Git.

## Sign in from the T3 terminal

Use the T3 container's terminal in this checkout. The T3 path uses the installed
client certificate. It needs no local Android tools, desktop or kubeconfig.
For rollout, deploy the bridge and [refresh T3's installed client](#refresh-the-mcp-client-and-rotate-its-identity)
before running the new commands. Pulling this checkout alone leaves the
persistent copy untouched.

```bash
bash scripts/android-session.sh login
```

If the phone is restarting, the T3 client waits up to five minutes for a
connection. Press Ctrl+C to cancel while waiting. The client sends the request
once and never repeats it after a TLS or response failure. The separate
five-minute window to open the browser starts when the server accepts the
request. Wait for the terminal to print the address.

1. Open [the private operator page](https://android.dummysui.monster/) within
   five minutes in **your own browser** on the home network. Keep it out of
   agent-controlled browser tabs, shared screens and recordings. Complete the
   Authentik consent for **Android Operator**. Only the enrolled operator can
   use this page. The terminal prints the fixed address with no login token.
2. Select **顯示手機畫面** for private use, then **開啟 yuu** if installed.
   Otherwise choose the pinned APK above
   or **yuu 商店頁** for Google Play. For Play, use the Android on-screen
   keyboard to sign into a dedicated Google account. Avoid syncing
   personal contacts, saved passwords or payment methods. Never enter
   credentials in chat or the terminal. Confirm **yuu HK & Macau** by
   **Dairy Farm Company Limited** and install it in Google Play. Stop if the
   device or region is incompatible. Do not substitute an unverified download.
3. Use **結束操作，保持暫停** to leave the phone private. To hand it back,
   finish all sensitive actions, select **交給 Agent** and read the privacy
   warning, then press **確認恢復** within one minute. The confirmation is
   disabled for the first second to prevent accidental double taps. This works from
   the initial page or after video drops. You can skip step 2 entirely.

The initial page starts no capture and sends no device input. The first
handoff click clears the display and requests a single-use confirmation tied
to the owner and tab. A new pause cancels it. Cancel or hide the tab to
withdraw an offer. If the browser loses contact, the offer expires after
one minute. A reloaded tab of the same authenticated browser can take over
once there is no active stream or outstanding offer. Neither handoff click
extends the session. The second click sends Home once. Control resumes only
after Android reports a supported launcher in the foreground. A persistent
`releasing` marker blocks agent access through cleanup, including failed
rollbacks. Under the device lock, the viewer checks the deadline after
the file removals and sets a single preallocated byte to record approval.
The controller consumes only a complete approval on the next request.
A new pause or operator request restores the private marker first.
An offline phone has to finish booting first. After handoff check MCP
`status` for `private=false`,
`android_version="16"` and `yuu=true`. If a response was lost, check status
before doing anything else. Use `bash scripts/android-session.sh pause` to
ensure the phone stays private.

The 540 × 960 stream targets up to 20 fps. Large frames are paced at about
4 MB/s. The browser decodes the newest frame in each burst and can skip a
superseded frame after decoding. It still paints at least every second decoded
frame during continuous motion and clears its pixel buffer when hidden.
Gestures still map to the full 720 × 1280 Android display.
If the Android virtual display stays open but sends no data for the first two
seconds, the viewer switches to in-memory Android screen captures for that
stream. This mode targets up to 6 fps for three seconds after sign-in or an
operator action, then up to 4 fps. Large frames and slower devices can reduce
both rates. Each capture and write requires the current operator's session.
Protected windows stay masked. Reconnect to retry the faster capture mode.

The page clears the display when the tab goes into the background. The overlay
distinguishes Android's two-minute capture limit from a dropped stream or a
denied connection. Press **重新連接畫面** once in the same visible tab. It waits
up to two minutes for the previous capture to stop and Android to finish
booting. Only the authenticated read-only check repeats, every four seconds
after a temporary outage. Neither checking readiness nor reconnecting resets
the idle timer. Reconnecting never replays input.
Hiding the tab or ending the session cancels the wait.
If another tab owns the display, close that tab and use **重新整理頁面**.
**結束操作，保持暫停** clears local pixels immediately. If the server cannot
confirm the close, the display stays hidden and the page reports that
the server state is unknown.

After an interruption during sign-in, check the app's current state before
requesting another code. A stream failure cannot tell you whether the app
accepted the previous submission. Idle sessions expire after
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
device is incompatible, stop. Respect integrity checks and never substitute
an unverified APK.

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

The project-scoped `android` stdio MCP uses `status`, `health`, `open_yuu` (default
`store`), `elements`, `screenshot`, `tap`, `swipe`, `key`, `type_text`,
`prepare_yuu_install` and `install_yuu_apk`. The Play handoff
checks for the exact package. If absent, it pauses control and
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
- Both container images are pinned by digest. The
  [base image](https://github.com/budtmo/docker-android/tree/v3.9.1-p3)
  supplies emulator 37.3.10 and ADB. A separate init container downloads
  [Google's release-signed Play system](https://developer.android.com/studio/run/managing-avds)
  from the [official SDK catalogue](https://dl.google.com/android/repository/sys-img/google_apis_playstore/sys-img2-3.xml).
  It verifies the pinned API 36.1 revision 4 archive before extraction and
  mounts the cached x86_64 image read-only. This phone uses the standard
  page-size variant with Android's ARM64 translation support.
  Review the [SDK terms](https://developer.android.com/studio/terms) for development
  and testing. The startup wrapper obtains the node-specific device group and
  drops UID and GID before starting ADB and the emulator. Only the
  [registrar](https://github.com/squat/generic-device-plugin) needs write access
  to kubelet's device plugin directory. The admission policy reserves its
  extended resource for this namespace. Do not grant the emulator privileged mode.

## Android CLI for recurring agent tasks

The [CLI](../../scripts/cli-anything-android) shares the installed Python
environment, client identity and control bridge with MCP. It needs no local
ADB, new listener or Android deployment. For agent use, put `--json` before
the verb and request the narrowest result that answers the question.

```bash
cli-anything-android --json status
cli-anything-android --json health
cli-anything-android --json yuu open
cli-anything-android --json yuu games
cli-anything-android --json yuu games --active
```

The last three commands may open yuu or switch views. The games commands
recognize the Traditional Chinese home tile and Playtime tabs. They report
`empty` only on a recognized empty view. `inspect` returns the requested
tab and `tab_verified=false` when the selected tab cannot be confirmed.
On the Seeker, this includes a visible Playtime tab strip with all other
content filtered out or still loading. Check the current view before
acting again. A visible empty message for the opposite tab still causes
the command to wait for the requested view.
Neither establishes why a game is unavailable. Checking a tab never installs,
launches or plays a game. Leave sign-in and Play confirmation to the operator.

Use `--help` for commands or `repl` for an interactive terminal. The default
package is yuu. On the emulator use `--app` for another already-open app. The CLI filters
snapshot labels and IDs, omits free text, and keeps no UI history. For example,
check the Active tab without tapping it.

```bash
cli-anything-android --json --timeout 5 wait --id simple-tab-1
cli-anything-android --json tap --text '進行中' --id simple-tab-1 --dry-run
```

Remove `--dry-run` only for an intended tap. The selector must resolve to one
enabled, actionable target on two reads. `--expect` refuses to tap if the
expected label is already visible, then checks for its appearance after
the tap. Choose text unique to the next view. Each wait has a polling
budget of up to 60 seconds. A final bridge call can finish later. Zero
makes a single observation without retries. For a new launch that observation
checks foreground health and, only if yuu is confirmed, reads its UI. Exit codes
are 0 for a result, 1 for a refused or unverified operation and 2 for usage.
Check the result fields even on success, including `private` and `state`.

The input lock covers this installation only. Avoid simultaneous MCP or
viewer gestures. The window can still change between a read and input.
An error with `effect=unknown` means the last action may have reached Android.
`effect=acknowledged` means Android accepted an action and a later check failed.
Read the current state before doing anything else. Never retry a write blindly.

## Diagnose and stop

If the private URL returns HTTP 503 with `no available server`, check
`bash scripts/android-session.sh check` in T3. The headless control Service
also loses its DNS address when the Pod has no ready endpoint. Renewing a
private session cannot bring a failed emulator back online. In Argo CD,
check the Android Pod's container states and the emulator's previous
lifecycle messages. Verify node health and the single volume attachment
before taking any recovery action.

An emulator exit of `-11` means the host process received `SIGSEGV`. Check
the restart time, last container state and memory pressure separately.
`SDK graphics error.` and `SDK ADB error.` identify terms in a filtered
SDK message. They cannot establish the cause of the crash. Never log the
full SDK output. Wait for Kubernetes to restart the emulator on the existing
Android 16 volume. Test renderer changes on a separate disposable profile.

The emulator exited with `SIGSEGV` when launching yuu with the viewer
closed, including with guest Vulkan disabled. The phone now uses
[`swangle`](https://developer.android.com/studio/run/emulator-acceleration)
for OpenGL ES. ANGLE uses SwiftShader on the host. KVM stays enabled and
[`-feature -Vulkan`](https://developer.android.com/studio/run/emulator-troubleshooting)
still disables guest Vulkan. Apps requiring guest Vulkan may fail to start.
To roll back the renderer, restore `GPU_MODE` to `"swiftshader"` and update
the matching test via GitOps. Keep the existing Android 16 volume.

After a graphics change, wait for the guest load to settle. Launch yuu once
with the viewer closed, then check foreground, guest uptime and container
restart count for at least a minute. Android previously acknowledged the
launch and the emulator exited about 13 seconds later. Verify that the app
responds before testing video separately.

For repeated DNS failures or slow input, compare the worker's Ready
transitions, available memory and I/O pressure with the timestamps of CI
jobs. The scheduler's allocatable memory may exceed the guest's current
ballooned capacity. Check the VM's actual memory in Grafana. Keep the
phone on PVE2 and check runner labels before relaxing placement constraints.

An unclean worker restart can leave an AVD process marker behind. Linux can
assign that ID to ADB, one of its threads or the next emulator. As PID 1
in its private namespace, the supervisor holds locks on the phone home and
SDK instance before starting ADB. For an absent PID up to 128 it starts
and reaps short-lived children until allocation passes the old ID. It
rechecks that the ID is unused and the same marker is still present.
Only a matching pre-boot SDK conflict with the emulator's own recycled ID
permits one fresh launch after the first child exits, the instance lock
is reacquired and both the ID and marker are checked again. The SDK handles
its own stale marker. Never delete AVD lock files, force-detach a volume,
or start a second copy of this phone. If the conflict persists, check for
another writer and keep the data and private lock intact.

The first boot and a fresh ARM64 app installation can leave Android busy
even after the Play package becomes available. Check `status` before launching.
An Android acknowledgement alone does not confirm yuu has opened. Check
`foreground` for `com.yuurewards.app` and give the phone time to settle if it
returned to the launcher. Avoid repeating a command whose response was lost.

Outside private mode, use MCP `health` or run this in the T3 terminal.

```bash
phone="$HOME/.local/share/t3-android"
"$phone/venv/bin/python" -I "$phone/android_mcp.py" health
```

After a reboot, check `uptime_s` and `load_1m` before opening yuu. This phone
has two virtual CPUs. The load average counts runnable tasks and tasks in
uninterruptible sleep. Sustained load well above two can mean that boot
work is still competing for CPU or storage. Let it settle and compare
another sample. Android can report `booted=true` before it is responsive.

If Android reports no focused window after idle, check `display_asleep`.
When true, send MCP `key(name="wake")` once and check health and the current
screen again. With no focused window the controller accepts only this key
when Android confirms sleep or doze. It never dismisses a lock screen.
On Android 16 QPR2 the global power state must agree with the reported
power groups. An inconclusive reading leaves `display_asleep` null.
Private mode still requires the operator to hand back control.

For an empty yuu Play catalogue, `health` reports the Android AppOps mode
for yuu's usage access in `yuu_usage_mode` and the recorded install source
in `yuu_installer` (`play`, `shell` or `unrecorded`). A null field means
the probe was inconclusive. These checks cannot establish eligibility,
Play certification or whether the user is signed in to Google Play.
Check the in-app Help and Active tabs before installing a game.
Chrome's address bar is omitted from `elements` because support URLs
may include identifiers. Keep personal screens and screenshots private.

Check `yuu_foreground` again after launch. If `yuu_anr_dialog=true`, Android
is showing the unresponsive-app dialog for the main yuu process. Use the
private operator page to inspect it and choose **Wait** or **Close app**.
Never tap blindly or replay a launch while focus is unknown. The last three
exit categories can predate the current launch and do not identify a live
dialog.

The report also includes available guest RAM in MiB and 10-second CPU, I/O
and memory pressure percentages where available. A missing reading is
`null`. Each probe times out after two seconds. No window titles, other
app names, raw Android reports or screen content are returned.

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

Expect one available phone, a bound `android-home-api36`, a Ready certificate and
one KVM device per eligible node. On a new volume Ready can mean that the
authenticated setup interface is available. Use `status` for the Play and
ADB state. For Pending pods, check scheduler events,
node requests and device registration before changing VM capacity. Confirm
`/dev/kvm`, nested virtualization and the kubelet plugin path on each worker.
For TLS issues check certificate expiry and the DNS-01 challenge. Do not
disable verification. Avoid exporting logs or inspecting account files.

The first cold start downloads about 2 GB from Google. Check the
`prepare-image` init container if the Pod remains in Init. The original
Android 14 volume `android-home` retains its existing private lock and data.
It is not mounted in the new Pod. To roll back, revert the Android upgrade
commit through GitOps, restoring the matching API 34 boot code, deployment
and PVC reference together. Never point either system at another version's
userdata. The retained PVC can be reattached only to its matching release.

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
are gone. The namespace and both 16 GiB Longhorn PVCs are retained. The volumes
and their backups contain the account state and ADB identity. Protect them as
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

To add or refresh the CLI in that environment, install reviewed copies with
no gestures in flight. Click is already pinned in the client lock. Keep the
[Android skill](../../skills/cli-anything-android/SKILL.md) and
[gameplay skill](../../skills/android-gameplay/SKILL.md) in the shared
T3 skills directory. The following links are for the initial installation.
When updating, verify existing links instead of replacing unrelated files.

```bash
set -euo pipefail
phone="$HOME/.local/share/t3-android"
install -m 0600 scripts/android_cli.py scripts/android_ui.py "$phone/"
install -m 0700 scripts/cli-anything-android "$phone/cli-anything-android"
skill="$HOME/.agents/skills/cli-anything-android"
install -D -m 0600 skills/cli-anything-android/SKILL.md "$skill/SKILL.md"
game_skill="$HOME/.agents/skills/android-gameplay"
for file in SKILL.md agents/openai.yaml references/bloom-tiles.md; do
  install -D -m 0600 "skills/android-gameplay/$file" "$game_skill/$file"
done
for bin in "$HOME/.local/bin" "$HOME/.local/share/t3-harness/bin"; do
  mkdir -p "$bin"
  entry="$bin/cli-anything-android"
  if [[ -L "$entry" ]]; then
    test "$entry" -ef "$phone/cli-anything-android"
  else
    ln -sT "$phone/cli-anything-android" "$entry"
  fi
done
cli-anything-android --json status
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
