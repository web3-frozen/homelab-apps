// One operation over the existing authenticated USB transport. Never capture
// the display, use a cached image, or inject a gesture with an unspecified UID.
package homelab.android;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.IActivityTaskManager;
import android.app.TaskInfo;
import android.app.UiAutomation;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.IPackageManager;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Matrix;
import android.graphics.Point;
import android.graphics.Rect;
import android.graphics.RegionIterator;
import android.hardware.HardwareBuffer;
import android.hardware.input.IInputManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.InputConfig;
import android.os.IPowerManager;
import android.os.Looper;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import android.view.InputWindowHandle;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.window.TaskSnapshot;
import android.window.WindowInfosListener;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;

public final class SeekerPlay extends WindowInfosListener
        implements UiAutomation.OnAccessibilityEventListener {
    private static final int CHECK = 0, SCREEN = 1, TAP = 2, SWIPE = 3, ACTIVITY = 4, PREFLIGHT = 5, BACK = 6, RETURN_YUU = 7;
    private static final String STORE = "com.android.vending";
    private static final String YUU = "com.yuurewards.app";
    private static final Pattern PRIVATE = Pattern.compile(
            "auth|credential|sign[ _-]?in|log[ _-]?in|account|pass(?:word|code|key)|"
            + "verif(?:y|ication)|otp\\b|one.time|pin[_ ]?code|wallet|seed phrase|recovery phrase|"
            + "payment|paywall|checkout|purchase|billing|credit.card|paypal|banking|"
            + "permission|consent|browser|"
            + "edittext|autocomplete|chat|@[\\w-]+\\.\\w+|密碼|密钥|密鑰|驗證|验证|登[入錄录]|"
            + "付款|結帳|结账|購買|购买|錢包|钱包|帳戶|账户|賬戶|授权|授權|助記詞|助记词",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
    private static final Pattern EDIT_CLASS = Pattern.compile(
            "edittext|autocomplete", Pattern.CASE_INSENSITIVE);
    // Inside a visible non-banner in-game WebView (which already rejects all
    // password/editable/IME/text-edit controls, FLAG_SECURE, and foreign UIDs),
    // block credentials, OTPs, secrets, cards, inputs, and personal emails
    // without falsely tripping on third-party ad copy like "In-app purchases".
    private static final Pattern WEBVIEW_SECRET = Pattern.compile(
            "pass(?:word|code|key)|verif(?:y|ication)[ _-]?code|otp\\b|one.time|pin[_ ]?code|"
            + "seed phrase|recovery phrase|credit.card|edittext|autocomplete|@[\\w-]+\\.\\w+|"
            + "密碼|密钥|密鑰|助記詞|助记词|驗證碼|验证码",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
    private static final int EXCLUDED = ApplicationInfo.FLAG_SYSTEM
            | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP | ApplicationInfo.FLAG_DEBUGGABLE
            | ApplicationInfo.FLAG_TEST_ONLY | ApplicationInfo.FLAG_SUSPENDED;

    private final IActivityTaskManager tasks = ActivityTaskManager.getService();
    private final IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
    private final IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
    private final ITrustManager trust = ITrustManager.Stub.asInterface(ServiceManager.getService("trust"));
    private final long start = SystemClock.elapsedRealtime();
    private final int action, uid, task, width, height, x, y, endX, endY, duration;
    private final String app, activity;
    private int rotation;
    private volatile boolean windowsChanged;
    private volatile boolean observerChanged;
    private final CountDownLatch firstReport = new CountDownLatch(1);
    private final MessageDigest inputDigest;
    private ArrayList<IBinder> windowTokens;
    private byte[] geometry;
    private long frameUntil;
    private boolean downAttempted;
    private UiAutomation ui;
    private Handler callbacks;
    private static final int NO_APP = -1, INVALID_WINDOW = -2;
    private int gameWindow = NO_APP;
    private int initialAddition = NO_APP;
    private int nodeCount;
    private int bannerTop;
    private int redactedTop;
    private int taskActivities;
    private int webVisibleNodes;
    // Only the calling thread sets these fixed checkpoints. Never include a
    // window, node, exception message or any other device-supplied string.
    private String captureCheck;

    private boolean refuse(String check) {
        captureCheck = check;
        return false;
    }

    // Record a change only when it actually blocks a check. Events during
    // teardown cannot replace an earlier refusal, especially a policy stop.
    // Use the report monitor so a decision cannot race an input transform
    // or touch region that is still being compared with the baseline.
    private synchronized boolean unchanged() {
        return !windowsChanged || refuse(observerChanged ? "observer_changed" : "input_changed");
    }

    // UiAutomation posts changes to its local callback looper. Place a
    // marker behind already queued messages without holding either observer
    // lock. Only the initial window publication gets a settling interval.
    private boolean drainCallbacks(long delay) throws InterruptedException {
        if (!unchanged()) return false;
        CountDownLatch marker = new CountDownLatch(1);
        if (!callbacks.postDelayed(marker::countDown, delay)
                || !marker.await(250, TimeUnit.MILLISECONDS)) return refuse("observer_changed");
        return unchanged();
    }

    // The focus query itself can block while UiAutomation queues a change.
    // Finish with a marker on the callback looper, with no further Binder
    // query between that marker and the protected operation.
    private boolean observedFocus() throws Exception {
        return drainCallbacks(0) && focused() && drainCallbacks(0);
    }

    @Override
    public synchronized void onAccessibilityEvent(AccessibilityEvent event) {
        // Android can publish the initial app window while we await its
        // ID. Record at most one addition for comparison with the full
        // metadata check. Never read a source node, notification or text.
        if (gameWindow == NO_APP && initialAddition == NO_APP
                && event.getEventType() == AccessibilityEvent.TYPE_WINDOWS_CHANGED
                && event.getWindowChanges() == AccessibilityEvent.WINDOWS_CHANGE_ADDED
                && event.getDisplayId() == 0 && event.getWindowId() >= 0) {
            initialAddition = event.getWindowId();
            return;
        }
        if ((event.getEventType() & GameObserver.CHANGES) != 0) {
            observerChanged = true;
            windowsChanged = true;
        }
    }

    private synchronized boolean bindInitialWindow(int selected) {
        if (!unchanged()) return false;
        if (initialAddition != NO_APP && initialAddition != selected) return refuse("observer_changed");
        gameWindow = selected;
        return true;
    }

    private void number(int value) {
        inputDigest.update((byte) (value >>> 24));
        inputDigest.update((byte) (value >>> 16));
        inputDigest.update((byte) (value >>> 8));
        inputDigest.update((byte) value);
    }

    private void rect(Rect bounds) {
        number(bounds.left);
        number(bounds.top);
        number(bounds.right);
        number(bounds.bottom);
    }

    private void matrix(Matrix transform) {
        float[] entries = new float[9];
        transform.getValues(entries);
        for (float value : entries) number(Float.floatToIntBits(value));
    }

    @Override
    public synchronized void onWindowInfosChanged(InputWindowHandle[] handles, DisplayInfo[] displays) {
        // Android schedules a first report even for a motionless game. Verify
        // that report instead of trusting a possibly empty registration result.
        // Compare only input metadata, never titles or other window contents.
        boolean primary = false, found = false, verified = false;
        ArrayList<IBinder> tokens = new ArrayList<>();
        try {
            if (handles == null || handles.length > 1024 || displays == null) return;
            inputDigest.reset();
            for (DisplayInfo display : displays) {
                if (display.mDisplayId != 0) continue;
                if (primary || display.mTransform == null || display.mLogicalSize == null) return;
                primary = true;
                number(display.mLogicalSize.getWidth());
                number(display.mLogicalSize.getHeight());
                matrix(display.mTransform);
            }
            if (!primary) return;
            int rectangles = 0;
            Rect part = new Rect();
            for (InputWindowHandle h : handles) {
                if (h.displayId != 0 || (h.inputConfig & InputConfig.NOT_VISIBLE) != 0) continue;
                if (h.transform == null || h.touchableRegion == null || h.frame == null) return;
                if (h.ownerUid == uid && (h.layoutParamsFlags & (WindowManager.LayoutParams.FLAG_SECURE
                        | WindowManager.LayoutParams.FLAG_SHOW_WALLPAPER)) != 0) return;
                if (h.ownerUid == uid && h.token != null && !h.frame.isEmpty()
                        && (h.inputConfig & (InputConfig.NOT_FOCUSABLE | InputConfig.NOT_TOUCHABLE)) == 0) {
                    if (found) {
                        windowsChanged = true;
                        return;
                    }
                    found = true;
                }
                // Binder objects compare within one process only. The proof
                // shared across capture and input uses stable numeric data.
                tokens.add(h.token);
                number(h.token == null ? 0 : 1);
                number(h.ownerUid);
                number(h.inputConfig);
                number(h.layoutParamsType);
                number(h.layoutParamsFlags);
                rect(h.frame);
                matrix(h.transform);
                number(Float.floatToIntBits(h.scaleFactor));
                number(h.surfaceInset);
                RegionIterator parts = new RegionIterator(h.touchableRegion);
                while (parts.next(part)) {
                    if (++rectangles > 4096) return;
                    inputDigest.update((byte) 1);
                    rect(part);
                }
                inputDigest.update((byte) 0);
            }
            if (!found) return;
            byte[] current = inputDigest.digest();
            if (geometry == null) {
                windowTokens = tokens;
                geometry = current;
            } else if (!windowTokens.equals(tokens) || !MessageDigest.isEqual(geometry, current)) {
                return;
            }
            verified = true;
        } finally {
            if (!verified) windowsChanged = true;
            firstReport.countDown();
        }
    }

    private SeekerPlay(DataInputStream in) throws Exception {
        inputDigest = MessageDigest.getInstance("SHA-256");
        action = in.readUnsignedByte();
        uid = in.readInt();
        task = in.readInt();
        width = in.readInt();
        height = in.readInt();
        x = in.readInt();
        y = in.readInt();
        endX = in.readInt();
        endY = in.readInt();
        duration = in.readInt();
        app = in.readUTF();
        activity = in.readUTF();
    }

    private boolean point(int a, int b) {
        return a >= 24 && b >= 24 && a < width - 24 && b < height - 24;
    }

    private boolean valid() {
        if (uid < 10000 || uid > 19999 || task <= 0
                || !((width == 1200 && height == 2670) || (width == 2670 && height == 1200))
                || app.length() > 160 || !app.matches("[a-zA-Z]\\w*(\\.[a-zA-Z]\\w*)+")
                || app.startsWith("android.") || app.startsWith("com.android.")
                || app.startsWith("com.google.android.") || app.equals("com.yuurewards.app")
                || activity.length() > 255 || !activity.matches("[a-zA-Z_$][a-zA-Z0-9_$.]*")) {
            return false;
        }
        if (action == TAP) return point(x, y) && endX == x && endY == y && duration == 0;
        if (action == SWIPE) return point(x, y) && point(endX, endY)
                && duration >= 80 && duration <= 1000 && (x != endX || y != endY);
        return (action == CHECK || action == SCREEN || action == ACTIVITY
                || action == PREFLIGHT || action == BACK || action == RETURN_YUU)
                && x == 0 && y == 0 && endX == 0 && endY == 0 && duration == 0;
    }

    private boolean needsGeometry() {
        return action == SCREEN || action == TAP || action == SWIPE
                || action == PREFLIGHT || action == BACK || action == RETURN_YUU;
    }

    private boolean matches(ComponentName name) {
        return name != null && app.equals(name.getPackageName()) && activity.equals(name.getClassName());
    }

    private boolean ready() throws Exception {
        long elapsed = SystemClock.elapsedRealtime() - start;
        return elapsed >= 0 && elapsed < 13000 && ActivityManager.getCurrentUser() == 0
                && power.isDisplayInteractive(0) && !windows.isKeyguardLocked()
                && !trust.isDeviceLocked(0, 0) && windows.getDefaultDisplayRotation() == rotation;
    }

    private boolean focused() throws Exception {
        if (!ready()) return false;
        TaskInfo top = tasks.getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || !top.isVisible || top.userId != 0
                || top.displayId != 0 || top.taskId != task || top.getWindowingMode() != 1
                || !matches(top.topActivity) || top.baseActivity == null
                || !app.equals(top.baseActivity.getPackageName())) return false;
        // A task snapshot is isolated from other tasks. Allow either a single
        // opaque activity or a 2-activity stack where both baseActivity and
        // topActivity belong to the verified game package (e.g. an opaque
        // in-game ad activity), with no stack depth changes mid-operation.
        if (needsGeometry()) {
            if (!top.isFocused || !top.isVisibleRequested
                    || top.numActivities < 1 || top.numActivities > 2
                    || (top.numActivities == 1 && !matches(top.baseActivity))
                    || top.isTopActivityTransparent
                    || top.isActivityStackTransparent) return refuse("task_isolation");
            if (taskActivities == 0) taskActivities = top.numActivities;
            else if (taskActivities != top.numActivities) return refuse("task_isolation");
        }
        return ready();
    }

    private boolean installedGame() throws Exception {
        IPackageManager pm = IPackageManager.Stub.asInterface(ServiceManager.getService("package"));
        PackageInfo pkg = pm.getPackageInfo(app, 0L, 0);
        if (pkg == null || !app.equals(pkg.packageName)) return false;
        ApplicationInfo info = pkg.applicationInfo;
        if (info == null || !info.enabled || info.uid != uid || !app.equals(info.packageName)
                || (info.flags & (EXCLUDED | ApplicationInfo.FLAG_INSTALLED)) != ApplicationInfo.FLAG_INSTALLED
                || (info.category != ApplicationInfo.CATEGORY_GAME
                    && (info.flags & ApplicationInfo.FLAG_IS_GAME) == 0)) return false;
        String[] names = pm.getPackagesForUid(uid);
        if (names == null || names.length != 1 || !app.equals(names[0])) return false;
        return playSource(pm.getInstallSourceInfo(app, 0));
    }

    private static boolean playSource(InstallSourceInfo source) {
        return source != null && STORE.equals(source.getInstallingPackageName())
                && STORE.equals(source.getInitiatingPackageName())
                && (source.getPackageSource() == PackageInstaller.PACKAGE_SOURCE_STORE
                    || source.getPackageSource() == PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED);
    }

    private boolean returnYuu(byte[] expected) throws Exception {
        // Resolve only the installed yuu launcher, before sampling the final
        // game controls. No intent fields or package names come from a caller.
        IPackageManager pm = IPackageManager.Stub.asInterface(ServiceManager.getService("package"));
        Intent launch = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                .setPackage(YUU).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        ResolveInfo result = pm.resolveIntent(launch, null, 0L, 0);
        ActivityInfo entry = result == null ? null : result.activityInfo;
        if (entry == null || !entry.exported || !entry.enabled || !YUU.equals(entry.packageName)
                || entry.name == null || entry.name.isEmpty() || entry.name.length() > 512) return false;
        ApplicationInfo target = entry.applicationInfo;
        if (target == null || !YUU.equals(target.packageName) || !target.enabled
                || target.uid < 10000 || target.uid > 19999 || target.uid == uid
                || (target.flags & (EXCLUDED | ApplicationInfo.FLAG_INSTALLED)) != ApplicationInfo.FLAG_INSTALLED
                || !playSource(pm.getInstallSourceInfo(YUU, 0))) return false;
        String[] owners = pm.getPackagesForUid(target.uid);
        if (owners == null || owners.length != 1 || !YUU.equals(owners[0])) return false;
        launch.setComponent(new ComponentName(YUU, entry.name));
        // Keep both observers attached through the actual dispatch. In
        // particular no second controller round trip can outlive this proof.
        if (!MessageDigest.isEqual(expected, currentControls()) || !observedFocus()) return false;
        long now = SystemClock.elapsedRealtime();
        if (frameUntil <= now || frameUntil > now + 30000 || windowsChanged) return false;
        int status = tasks.startActivityAsUser(null, "com.android.shell", null, launch, null,
                null, null, -1, 0, null, null, 0);
        return status == ActivityManager.START_SUCCESS || status == ActivityManager.START_TASK_TO_FRONT
                || status == ActivityManager.START_DELIVERED_TO_TOP;
    }

    private int invalidWindow(String check) {
        captureCheck = check;
        return INVALID_WINDOW;
    }

    // An absent application is distinct from an invalid window. Inspect
    // metadata only, without querying any application's control tree.
    private int readWindowId() {
        captureCheck = "window_cache";
        if (!unchanged() || !ui.clearCache()) return INVALID_WINDOW;
        captureCheck = "observer_windows";
        int selected = NO_APP;
        Rect bounds = new Rect();
        for (AccessibilityWindowInfo window : ui.getWindows()) {
            if (window.getDisplayId() != 0) return INVALID_WINDOW;
            window.getBoundsInScreen(bounds);
            if (window.getType() == AccessibilityWindowInfo.TYPE_APPLICATION) {
                if (selected != NO_APP || !window.isActive() || !window.isFocused()
                        || window.getId() < 0) return invalidWindow("window_game");
                if (bounds.left != 0 || bounds.top != 0 || bounds.right != width
                        || bounds.bottom != height) return invalidWindow("window_bounds");
                selected = window.getId();
            } else {
                if (window.getType() != AccessibilityWindowInfo.TYPE_SYSTEM
                        || window.isFocused() || window.isActive() || bounds.isEmpty()
                        || bounds.left < 0 || bounds.top < 0 || bounds.right > width
                        || bounds.bottom > height || (bounds.bottom > 180 && bounds.right > 220
                            && bounds.top < height - 220 && bounds.left < width - 220)) return invalidWindow("window_system");
                if (action != SCREEN && action != PREFLIGHT && action != RETURN_YUU
                        && bounds.left <= Math.max(x, endX)
                        && bounds.top <= Math.max(y, endY) && bounds.right > Math.min(x, endX)
                        && bounds.bottom > Math.min(y, endY)) return INVALID_WINDOW;
            }
        }
        return selected;
    }

    // The test service can connect before Android publishes the app's
    // accessibility window ID. The deadline bounds starting further reads
    // after an absent ID. A synchronous Binder call can itself take longer.
    // Revalidate its result, never wait on an invalid or previously bound ID.
    private boolean awaitInitialWindow() throws Exception {
        captureCheck = "window_changed";
        if (!focused()) return false;
        long deadline = SystemClock.elapsedRealtime() + 1000;
        do {
            int selected = readWindowId();
            if (selected == INVALID_WINDOW) return false;
            captureCheck = "window_changed";
            if (!focused()) return false;
            if (!unchanged()) return false;
            if (selected >= 0) {
                // The window ID can arrive ahead of its matching ADD event.
                // The same observer guards this wait and the binding itself.
                if (!drainCallbacks(75) || !focused() || !drainCallbacks(0)) return false;
                return bindInitialWindow(selected);
            }
            long remaining = deadline - SystemClock.elapsedRealtime();
            if (remaining <= 0) break;
            SystemClock.sleep(Math.min(50, remaining));
            captureCheck = "window_changed";
            if (!focused()) return false;
            if (!unchanged()) return false;
        } while (SystemClock.elapsedRealtime() < deadline);
        return refuse("window_empty");
    }

    private boolean clearWindow() {
        int selected = readWindowId();
        if (selected == INVALID_WINDOW) return false;
        if (selected == NO_APP || gameWindow != selected) return refuse("window_changed");
        return unchanged();
    }

    private boolean overLimit() {
        return refuse(action == PREFLIGHT ? "controls_limit" : "controls_policy");
    }

    private int minBannerTop() {
        return height - height / 5;
    }

    private boolean bottomBannerBounds(Rect bounds) {
        return !bounds.isEmpty()
                && bounds.left >= 0 && bounds.right <= width
                && bounds.top >= minBannerTop() && bounds.bottom <= height
                && bounds.bottom >= height - Math.min(280, height / 5);
    }

    private int maskTop(int top) {
        if (top >= height) return height;
        return Math.max(0, (top - 8) & ~1);
    }

    private int touchLimitY() {
        return redactedTop < height ? Math.min(height - 24, redactedTop - 24) : height - 24;
    }

    private boolean safeTextActions(List<AccessibilityNodeInfo.AccessibilityAction> actions) {
        if (actions == null) return false;
        if (actions.size() > 128) return overLimit();
        for (AccessibilityNodeInfo.AccessibilityAction item : actions) {
            if (item == null) return false;
            int id = item.getId();
            if (id == 0x200000 /* ACTION_SET_TEXT */ || id == 0x8000 /* ACTION_PASTE */
                    || id == 0x10000 /* ACTION_CUT */
                    || id == 0x01020054 /* accessibilityActionImeEnter */) return false;
        }
        return true;
    }

    // Validate every node inside a hidden zero-size placeholder WebView (e.g. an
    // inactive ad ViewSwitcher slot). Any visible non-empty, editable, focused,
    // password or sensitive descendant still fails closed.
    private boolean hiddenWebView(AccessibilityNodeInfo node, int depth) {
        if (node == null) return refuse("controls_child");
        if (node.getWindowId() != gameWindow || node.getPackageName() == null
                || !app.contentEquals(node.getPackageName())) return refuse("controls_owner");
        captureCheck = "controls_policy";
        if (node.isPassword() || node.isEditable() || node.isTextEntryKey()
                || node.isAccessibilityDataSensitive()
                || node.isFocused() || node.isAccessibilityFocused()) return false;
        if (++nodeCount > 1024 || depth > 64) return overLimit();
        if (!unchanged()) return false;
        CharSequence className = node.getClassName();
        if (className != null && EDIT_CLASS.matcher(className).find()) return false;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        if (node.isVisibleToUser() && !bounds.isEmpty()) {
            return refuse(action == PREFLIGHT ? "controls_embedded" : "controls_policy");
        }
        int children = node.getChildCount();
        if (children < 0 || children > 1024) return overLimit();
        if (!safeTextActions(node.getActionList())) return false;
        for (int i = 0; i < children; i++) {
            if (!hiddenWebView(node.getChild(i), depth + 1)) return false;
        }
        return true;
    }

    // Validate every node inside a non-focused bottom-edge WebView strip.
    // Its pixels are painted solid black on-device and its coordinates are
    // excluded from all gestures; any sensitive, editable, focused or
    // above-strip node still fails closed.
    private boolean redactedWebView(AccessibilityNodeInfo node, int depth) {
        if (node == null) return refuse("controls_child");
        if (node.getWindowId() != gameWindow || node.getPackageName() == null
                || !app.contentEquals(node.getPackageName())) return refuse("controls_owner");
        captureCheck = "controls_policy";
        if (node.isPassword() || node.isEditable() || node.isTextEntryKey()
                || node.isAccessibilityDataSensitive()
                || node.isFocused() || node.isAccessibilityFocused()) return false;
        if (++nodeCount > 1024 || depth > 64) return overLimit();
        if (!unchanged()) return false;
        CharSequence className = node.getClassName();
        if (className != null && EDIT_CLASS.matcher(className).find()) return false;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        if (node.isVisibleToUser() && !bounds.isEmpty()) {
            if (bounds.top < minBannerTop()) {
                return refuse(action == PREFLIGHT ? "controls_embedded" : "controls_policy");
            }
            if (bounds.top < bannerTop) bannerTop = bounds.top;
        }
        int children = node.getChildCount();
        if (children < 0 || children > 1024) return overLimit();
        if (!safeTextActions(node.getActionList())) return false;
        for (int i = 0; i < children; i++) {
            if (!redactedWebView(node.getChild(i), depth + 1)) return false;
        }
        return true;
    }

    private boolean field(MessageDigest digest, CharSequence text, boolean webViewContext) {
        if (text == null) {
            digest.update((byte) 0xff);
            return true;
        }
        if (text.length() > 2048) return overLimit();
        if ((webViewContext ? WEBVIEW_SECRET : PRIVATE).matcher(text).find()) return false;
        byte[] value = text.toString().getBytes(StandardCharsets.UTF_8);
        digest.update((byte) (value.length >> 8));
        digest.update((byte) value.length);
        digest.update(value);
        return true;
    }

    private boolean controls(AccessibilityNodeInfo node, MessageDigest digest, int depth,
            boolean inWebView) {
        if (node == null) return refuse(depth == 0 ? "controls_root" : "controls_child");
        if (node.getWindowId() != gameWindow || node.getPackageName() == null
                || !app.contentEquals(node.getPackageName())) return refuse("controls_owner");
        captureCheck = "controls_policy";
        if (node.isPassword() || node.isEditable() || node.isTextEntryKey()
                || node.isAccessibilityDataSensitive()) return false;
        if (++nodeCount > 1024 || depth > 64) return overLimit();
        if (!unchanged()) return false;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        int children = node.getChildCount();
        if (children < 0 || children > 1024) return overLimit();
        // Redact non-focused bottom-edge banner WebViews on-device and skip
        // hidden zero-size placeholder WebViews. A focused bottom/hidden
        // WebView, root WebView, or visible non-banner WebView with no
        // accessible visible descendants fails closed. Other in-game WebViews
        // fall through to full strict privacy, editability and ownership checks.
        CharSequence className = node.getClassName();
        boolean visibleNonBannerWebView = false;
        if (className != null && "android.webkit.WebView".contentEquals(className)) {
            if (depth == 0) {
                return refuse(action == PREFLIGHT ? "controls_embedded" : "controls_policy");
            }
            if (bottomBannerBounds(bounds)) {
                if (node.isFocused() || node.isAccessibilityFocused()) return false;
                if (bounds.top < bannerTop) bannerTop = bounds.top;
                if (!safeTextActions(node.getActionList())) return false;
                // Domain-separated marker: 0xfe cannot start any normal field() value.
                digest.update((byte) 0xfe);
                if (!field(digest, bounds.flattenToString(), false)) return false;
                for (int i = 0; i < children; i++) {
                    if (!redactedWebView(node.getChild(i), depth + 1)) return false;
                }
                return true;
            }
            if (!node.isVisibleToUser() && bounds.isEmpty()) {
                if (node.isFocused() || node.isAccessibilityFocused()) return false;
                if (!safeTextActions(node.getActionList())) return false;
                // Domain-separated marker: 0xfc cannot start any normal field() value.
                digest.update((byte) 0xfc);
                if (!field(digest, bounds.flattenToString(), false)) return false;
                for (int i = 0; i < children; i++) {
                    if (!hiddenWebView(node.getChild(i), depth + 1)) return false;
                }
                return true;
            }
            if (children == 0) {
                return refuse(action == PREFLIGHT ? "controls_embedded" : "controls_policy");
            }
            visibleNonBannerWebView = true;
        }
        if (inWebView && node.isVisibleToUser() && !bounds.isEmpty()) {
            webVisibleNodes++;
        }
        String viewId = node.getViewIdResourceName();
        if (viewId != null && viewId.startsWith(app + ":id/")) {
            viewId = viewId.substring(app.length() + 4);
        }
        AccessibilityNodeInfo.CollectionItemInfo item = node.getCollectionItemInfo();
        AccessibilityNodeInfo.RangeInfo range = node.getRangeInfo();
        boolean webViewNode = inWebView || visibleNonBannerWebView;
        for (CharSequence text : new CharSequence[]{className, viewId, node.getUniqueId(),
                node.getText(), node.getContentDescription(), node.getHintText(),
                node.getPaneTitle(), node.getStateDescription(), node.getError(),
                node.getContainerTitle(), node.getTooltipText(), node.getSupplementalDescription(),
                item == null ? null : item.getColumnTitle(), item == null ? null : item.getRowTitle(),
                range == null ? null : Float.toString(range.getCurrent()),
                bounds.flattenToString(), Integer.toString(children)}) {
            if (!field(digest, text, webViewNode)) return false;
        }
        List<AccessibilityNodeInfo.AccessibilityAction> actions = node.getActionList();
        if (!safeTextActions(actions)) return false;
        digest.update((byte) actions.size());
        for (AccessibilityNodeInfo.AccessibilityAction action : actions) {
            if (action == null || !field(digest, Integer.toString(action.getId()), webViewNode)
                    || !field(digest, action.getLabel(), webViewNode)) return false;
        }
        digest.update((byte) node.getChecked());
        digest.update((byte) ((node.isEnabled() ? 1 : 0) | (node.isClickable() ? 2 : 0)
                | (node.isSelected() ? 4 : 0) | (node.isVisibleToUser() ? 8 : 0)
                | (node.isCheckable() ? 16 : 0) | (node.isLongClickable() ? 32 : 0)
                | (node.isScrollable() ? 64 : 0) | (node.isContentInvalid() ? 128 : 0)));
        int visibleBefore = webVisibleNodes;
        for (int i = 0; i < children; i++) {
            if (!controls(node.getChild(i), digest, depth + 1, webViewNode)) {
                return false;
            }
        }
        if (visibleNonBannerWebView && webVisibleNodes == visibleBefore) {
            return refuse(action == PREFLIGHT ? "controls_embedded" : "controls_policy");
        }
        return true;
    }

    private byte[] currentControls() throws Exception {
        captureCheck = "window_changed";
        if (!focused() || !clearWindow()) return null;
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        if (action != ACTIVITY) {
            if (geometry == null) return null;
            digest.update(geometry);
        }
        nodeCount = 0;
        bannerTop = height;
        redactedTop = height;
        webVisibleNodes = 0;
        // Binder calls can be slow. Revalidate after the window query,
        // before consuming any root nodes, and again before capture.
        captureCheck = "window_changed";
        if (!observedFocus()) return null;
        captureCheck = "controls_root";
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        captureCheck = "window_changed";
        if (!observedFocus()) return null;
        captureCheck = "controls_root";
        if (!controls(root, digest, 0, false) || !unchanged()) return null;
        redactedTop = maskTop(bannerTop);
        digest.update((byte) 0xfd);
        digest.update((byte) taskActivities);
        digest.update((byte) (redactedTop >>> 24));
        digest.update((byte) (redactedTop >>> 16));
        digest.update((byte) (redactedTop >>> 8));
        digest.update((byte) redactedTop);
        captureCheck = "controls_changed";
        return digest.digest();
    }

    // Android 16 marks an RGBA task snapshot as potentially translucent even
    // for a filling activity if its main window format isn't the OPAQUE
    // sentinel. Check the actual unscaled pixels on the device. Never flatten
    // transparency onto a background or accept a lost alpha channel.
    private boolean opaque(Bitmap copy, int w, int h) {
        if (copy.getConfig() != Bitmap.Config.ARGB_8888 || copy.getWidth() != w
                || copy.getHeight() != h || !copy.hasAlpha()) return false;
        int[] row = new int[w];
        for (int line = 0; line < h; line++) {
            copy.getPixels(row, 0, w, 0, line, w, 1);
            for (int color : row) {
                if ((color >>> 24) != 255) return refuse("snapshot_alpha");
            }
        }
        return true;
    }

    private static void redact(Bitmap bitmap, int w, int h, int fromRow) {
        if (fromRow >= h) return;
        int start = Math.max(0, fromRow);
        int[] black = new int[w];
        Arrays.fill(black, 0xff000000);
        for (int row = start; row < h; row++) {
            bitmap.setPixels(black, 0, w, 0, row, w, 1);
        }
    }

    private void screen(byte[] controls) throws Exception {
        int initialMask = redactedTop;
        // Fresh, task-only capture. Do not update the recents cache or touch disk.
        captureCheck = "window_changed";
        if (!observedFocus()) return;
        long until = SystemClock.elapsedRealtime() + 30000;
        captureCheck = "snapshot_request";
        TaskSnapshot image = tasks.takeTaskSnapshot(task, false);
        if (image == null) {
            captureCheck = "window_changed";
            if (focused() && observedFocus()) {
                captureCheck = "snapshot_request";
            }
            return;
        }
        ByteArrayOutputStream png = new ByteArrayOutputStream();
        try (HardwareBuffer buffer = image.getHardwareBuffer()) {
            Point size = image.getTaskSize();
            captureCheck = "snapshot_policy";
            if (buffer == null || !image.isRealSnapshot() || image.hasImeSurface()
                    || (buffer.getUsage() & HardwareBuffer.USAGE_PROTECTED_CONTENT) != 0) return;
            captureCheck = "snapshot_identity";
            if (!matches(image.getTopActivityComponent())
                    || image.getRotation() != rotation || size == null || size.x != width
                    || size.y != height) return;
            captureCheck = "window_changed";
            if (!observedFocus()) return;
            captureCheck = "snapshot_format";
            // RGB-only task buffers can have lost the original alpha even
            // when Android marks them opaque. Require RGBA at the source.
            int w = buffer.getWidth(), h = buffer.getHeight();
            if (w < 2 || h < 2 || w > width || h > height
                    || Math.abs(w * height - h * width) > Math.max(width, height)
                    || buffer.getFormat() != HardwareBuffer.RGBA_8888) return;
            captureCheck = "snapshot_bitmap";
            Bitmap hardware = Bitmap.wrapHardwareBuffer(buffer, image.getColorSpace());
            if (hardware == null) return;
            captureCheck = "snapshot_format";
            if (!hardware.hasAlpha()) return;
            captureCheck = "snapshot_bitmap";
            Bitmap copy = hardware.copy(Bitmap.Config.ARGB_8888, true);
            if (copy == null) return;
            captureCheck = "snapshot_format";
            if (!opaque(copy, w, h)) return;
            captureCheck = "window_changed";
            if (!unchanged() || !focused()) return;
            captureCheck = "snapshot_encode";
            if (initialMask < height) {
                if (!copy.isMutable()) return;
                int copyTop = (int) (((long) initialMask * h) / height);
                redact(copy, w, h, Math.max(0, copyTop - 2));
            }
            Bitmap preview = Bitmap.createScaledBitmap(copy, width / 2, height / 2, true);
            if (preview == null) return;
            if (initialMask < height) {
                if (!preview.isMutable()) {
                    preview = preview.copy(Bitmap.Config.ARGB_8888, true);
                    if (preview == null) return;
                }
                redact(preview, width / 2, height / 2, initialMask / 2);
            }
            if (!preview.compress(Bitmap.CompressFormat.PNG, 100, png) || png.size() > 3500000) return;
        }
        if (!MessageDigest.isEqual(controls, currentControls())) return;
        captureCheck = "window_changed";
        if (!focused() || !observedFocus()) return;
        captureCheck = null;
        new DataOutputStream(System.out).writeLong(until);
        System.out.write(controls);
        png.writeTo(System.out);
    }

    private boolean motion(IInputManager input, long down, int kind, float px, float py) throws Exception {
        float pressure = kind == MotionEvent.ACTION_UP || kind == MotionEvent.ACTION_CANCEL ? 0f : 1f;
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), kind, px, py,
                pressure, 1f, 0, 1f, 1f, 0, 0, 0x1002 /* touchscreen */, 0 /* display */);
        try {
            if (kind != MotionEvent.ACTION_CANCEL && (!clearWindow() || !focused()
                    || !observedFocus() || py >= touchLimitY()
                    || windowsChanged || SystemClock.uptimeMillis() - down > duration + 500)) return false;
            if (kind == MotionEvent.ACTION_DOWN) {
                // Use the same handset boot clock as the original capture,
                // including time spent connecting the observer for this gesture.
                long now = SystemClock.elapsedRealtime();
                if (frameUntil <= now || frameUntil > now + 30000) return false;
                downAttempted = true;
            }
            // Android rejects a different input target even if focus races the last check.
            return input.injectInputEventToTarget(event, 2 /* WAIT_FOR_FINISHED */, uid);
        } finally {
            event.recycle();
        }
    }

    private boolean gesture(byte[] expected) throws Exception {
        IInputManager input = IInputManager.Stub.asInterface(ServiceManager.getService("input"));
        windows.syncInputTransactions(false);
        if (!MessageDigest.isEqual(expected, currentControls()) || windowsChanged
                || y >= touchLimitY() || endY >= touchLimitY()) return false;
        long down = SystemClock.uptimeMillis();
        boolean completed = false;
        try {
            if (!motion(input, down, MotionEvent.ACTION_DOWN, x, y)) return false;
            while (true) {
                long elapsed = SystemClock.uptimeMillis() - down;
                if (elapsed < 0 || elapsed > duration + 500) return false;
                if (elapsed >= duration) break;
                SystemClock.sleep(Math.min(16, duration - elapsed));
                if (!focused() || windowsChanged) return false;
                float fraction = (float) (SystemClock.uptimeMillis() - down) / duration;
                if (fraction < 1 && !motion(input, down, MotionEvent.ACTION_MOVE,
                        x + fraction * (endX - x), y + fraction * (endY - y))) return false;
            }
            // Wait for pending input-window transactions before committing UP.
            windows.syncInputTransactions(false);
            if (!MessageDigest.isEqual(expected, currentControls()) || windowsChanged
                    || y >= touchLimitY() || endY >= touchLimitY()
                    || SystemClock.uptimeMillis() - down > duration + 500) {
                return false;
            }
            completed = motion(input, down, MotionEvent.ACTION_UP, endX, endY);
            return completed;
        } finally {
            // Never send an UP to complete a gesture that lost its target.
            if (downAttempted && !completed) motion(input, down, MotionEvent.ACTION_CANCEL, x, y);
        }
    }

    private boolean key(IInputManager input, long down, int kind, int flags) throws Exception {
        if ((flags & KeyEvent.FLAG_CANCELED) == 0 && (!clearWindow() || !focused()
                || !observedFocus() || windowsChanged
                || SystemClock.uptimeMillis() - down > 500)) return false;
        if (kind == KeyEvent.ACTION_DOWN) {
            long now = SystemClock.elapsedRealtime();
            if (frameUntil <= now || frameUntil > now + 30000) return false;
            downAttempted = true;
        }
        KeyEvent event = new KeyEvent(down, SystemClock.uptimeMillis(), kind,
                KeyEvent.KEYCODE_BACK, 0, 0, -1, 0, flags, 0x101 /* keyboard */);
        event.setDisplayId(0);
        return input.injectInputEventToTarget(event, 2 /* WAIT_FOR_FINISHED */, uid);
    }

    private boolean back(byte[] expected) throws Exception {
        IInputManager input = IInputManager.Stub.asInterface(ServiceManager.getService("input"));
        windows.syncInputTransactions(false);
        if (!MessageDigest.isEqual(expected, currentControls()) || windowsChanged) return false;
        long down = SystemClock.uptimeMillis();
        boolean completed = false;
        try {
            if (!key(input, down, KeyEvent.ACTION_DOWN, 0)) return false;
            windows.syncInputTransactions(false);
            if (!MessageDigest.isEqual(expected, currentControls()) || windowsChanged
                    || SystemClock.uptimeMillis() - down > 500) {
                return false;
            }
            completed = key(input, down, KeyEvent.ACTION_UP, 0);
            return completed;
        } finally {
            if (downAttempted && !completed) {
                key(input, down, KeyEvent.ACTION_UP, KeyEvent.FLAG_CANCELED);
            }
        }
    }

    private void observed(DataInputStream in) throws Exception {
        captureCheck = "observer_start";
        byte[] expected = new byte[32];
        long holdUntil = action == ACTIVITY ? in.readLong() : 0;
        if (action == TAP || action == SWIPE || action == BACK || action == RETURN_YUU) {
            frameUntil = in.readLong();
            in.readFully(expected);
        }
        if (Looper.getMainLooper() == null) Looper.prepareMainLooper();
        HandlerThread thread = new HandlerThread("game-window");
        thread.start();
        try {
            GameObserver observer = new GameObserver();
            Looper looper = thread.getLooper();
            callbacks = new Handler(looper);
            ui = new UiAutomation(looper, observer);
            try {
                captureCheck = "observer_connect";
                ui.connectWithTimeout(GameObserver.OPTIONS, 1500);
                try {
                    captureCheck = "observer_flags";
                    AccessibilityServiceInfo info = ui.getServiceInfo();
                    if (info == null || (info.flags & AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS) == 0
                            || (info.eventTypes & GameObserver.CHANGES) != GameObserver.CHANGES) return;
                    // Give delayed registration events time to settle once,
                    // before binding a window or reading controls. The input
                    // observer remains active throughout. Never reset a change,
                    // wait out a bound window event or retry an operation.
                    captureCheck = "observer_changed";
                    try {
                        ui.waitForIdle(175, 1250);
                    } catch (TimeoutException busy) {
                        if (action == PREFLIGHT) captureCheck = "observer_busy";
                        return;
                    }
                    if (!unchanged()) return;
                    ui.setOnAccessibilityEventListener(this);
                    if (!awaitInitialWindow()) {
                        if (action == PREFLIGHT && "observer_changed".equals(captureCheck)) {
                            captureCheck = "observer_initial";
                        }
                        return;
                    }
                    if (action == SCREEN) {
                        byte[] controls = currentControls();
                        if (controls != null) screen(controls);
                    } else if (action == PREFLIGHT) {
                        // Never take a snapshot, emit a control digest or
                        // signal user activity. The result grants no input.
                        if (currentControls() == null) return;
                        captureCheck = "window_changed";
                        if (!observedFocus()) return;
                        captureCheck = null;
                        System.out.write('C');
                    } else if (action == RETURN_YUU) {
                        if (returnYuu(expected)) System.out.write('R');
                    } else if (action == ACTIVITY) {
                        if (currentControls() == null || !observedFocus()) return;
                        long now = System.currentTimeMillis();
                        if (holdUntil <= now || holdUntil > now + 600000) return;
                        power.userActivity(0, SystemClock.uptimeMillis(), 0, 0);
                        System.out.write('K');
                    } else if ((action == TAP || action == SWIPE) && gesture(expected)) {
                        System.out.write('K');
                    } else if (action == BACK && back(expected)) {
                        System.out.write('K');
                    }
                } finally {
                    ui.disconnect();
                }
            } finally {
                // Also detach our own client if the connection timed out.
                observer.disconnect();
            }
        } finally {
            thread.quitSafely();
        }
    }

    private void run(DataInputStream in) throws Exception {
        if (!valid() || windows.isSafeModeEnabled()) return;
        rotation = windows.getDefaultDisplayRotation();
        if (rotation < 0 || rotation > 3 || ((rotation & 1) == 0) != (width == 1200)
                || !focused()) return;
        if (!installedGame()) {
            System.out.write('N');
            return;
        }
        boolean needsGeometry = needsGeometry();
        if (needsGeometry) {
            captureCheck = "input_permission";
            if (ActivityManager.checkUidPermission("android.permission.ACCESS_SURFACE_FLINGER",
                    2000 /* shell */) != 0) return;
            captureCheck = "input_register";
            register();
        }
        try {
            if (needsGeometry) {
                captureCheck = "input_timeout";
                if (!firstReport.await(1200, TimeUnit.MILLISECONDS)) return;
                captureCheck = "input_geometry";
                if (geometry == null || !unchanged()) return;
            }
            captureCheck = null;
            release(in);
        } finally {
            if (needsGeometry) unregister();
        }
    }

    private void release(DataInputStream in) throws Exception {
        // Only the controller can release an operation after rechecking the
        // native window. UI inspection stays on this device.
        System.out.write('0' + rotation);
        System.out.flush();
        if (in.read() != 1 || !focused() || !installedGame() || !focused()) return;
        if (action == CHECK) System.out.write('K');
        else observed(in);
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 0) return;
        DataInputStream in = new DataInputStream(System.in);
        SeekerPlay play = new SeekerPlay(in);
        try {
            play.run(in);
        } finally {
            // A denial is disjoint from the rotation byte and frame proof.
            // Never append to an image, or diagnose a gesture or status call.
            if ((play.action == SCREEN || play.action == PREFLIGHT) && play.captureCheck != null) {
                System.out.print("!" + play.captureCheck);
            }
            System.out.flush();
        }
    }
}
