// In-memory Android SDK stand-ins. No physical device or private data.
import android.accessibilityservice.AccessibilityServiceInfo;
import android.accessibilityservice.IAccessibilityServiceClient;
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.IActivityTaskManager;
import android.app.UiAutomation;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.*;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.hardware.input.IInputManager;
import android.os.IBinder;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.InputEvent;
import android.view.InputWindowHandle;
import android.view.IWindowManager;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import android.view.accessibility.IAccessibilityManager;
import android.window.TaskSnapshot;
import android.window.WindowInfosListener;
import homelab.android.SeekerPlay;
import java.io.*;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

public final class VerifyPlay implements IBinder, IActivityTaskManager, IInputManager,
        IPowerManager, ITrustManager, IPackageManager, IWindowManager, IAccessibilityManager {
    private static final String APP = "example.game", NAME = "org.engine.Player";
    private static final String YUU = "com.yuurewards.app";
    private final ActivityInfo launcher = new ActivityInfo();
    private final InstallSourceInfo yuuSource = new InstallSourceInfo();
    private int launches, launchResult = ActivityManager.START_TASK_TO_FRONT;
    private Runnable onResolve = () -> {};
    private static final ComponentName MAIN = new ComponentName(APP, NAME);
    private static final ComponentName OTHER = new ComponentName("example.other", NAME);
    private final ActivityTaskManager.RootTaskInfo top = new ActivityTaskManager.RootTaskInfo();
    private final ApplicationInfo info = new ApplicationInfo();
    private final InstallSourceInfo source = new InstallSourceInfo();
    private final TaskSnapshot image = new TaskSnapshot();
    private final List<MotionEvent> events = new ArrayList<>();
    private final List<KeyEvent> keyEvents = new ArrayList<>();
    private boolean interactive = true, locked, keyguard, safe, shared;
    private boolean nullSnapshot;
    private int rotation, captures, signals, reads;
    private Runnable onDown = () -> {}, onScreen = () -> {}, onRelease = () -> {};
    private Runnable onDetach = () -> {};
    private int failKind = -1;
    private int syncs, coverAt, checksUntilFocusLoss;
    private int checksUntilQueuedChange;
    private Runnable queuedChange = () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
    private long holdMs = 30000;
    private long frameMs = 30000, registrationDelay;
    private static byte[] controlSignature = new byte[32];
    private IAccessibilityServiceClient observer;

    public void registerUiTestAutomationService(IBinder owner, IAccessibilityServiceClient client,
            AccessibilityServiceInfo info, int userId, int flags) {
        assert owner != null && client != null && observer == null && userId == 0 && flags == 5;
        assert info.flags == (64 | 2 | 16) && info.feedbackType == 16;
        assert info.capabilities == 1 && !info.tool;
        observer = client;
        if (UiAutomation.service != null && !UiAutomation.rejectFlags) UiAutomation.service = info;
        SystemClock.elapsed += registrationDelay;
    }

    public void unregisterUiTestAutomationService(IAccessibilityServiceClient client) {
        assert client != null && client == observer;
        onDetach.run();
        observer = null;
    }

    public void syncInputTransactions(boolean animations) {
        assert !animations && WindowInfosListener.current != null;
        if (++syncs == coverAt) WindowInfosListener.changed();
    }

    public boolean isSafeModeEnabled() { return safe; }
    public boolean isKeyguardLocked() { return keyguard; }
    public boolean isDisplayInteractive(int id) { assert id == 0; return interactive; }
    public boolean isDeviceLocked(int user, int id) { assert id == 0 && user == 0; return locked; }
    public int getDefaultDisplayRotation() { return rotation; }
    public ActivityTaskManager.RootTaskInfo getFocusedRootTaskInfo() {
        assert interactive && !locked && !keyguard && !safe && ActivityManager.user == 0;
        if (checksUntilFocusLoss > 0 && --checksUntilFocusLoss == 0) return null;
        if (checksUntilQueuedChange > 0 && --checksUntilQueuedChange == 0) {
            Handler.pending = queuedChange;
        }
        return top;
    }
    public void userActivity(int id, long t, int event, int flags) {
        assert id == 0 && event == 0 && flags == 0 && !locked && interactive;
        signals++;
    }
    public TaskSnapshot takeTaskSnapshot(int id, boolean update) {
        assert id == 41 && !update && !locked && interactive;
        captures++;
        onScreen.run();
        return nullSnapshot ? null : image;
    }
    public boolean injectInputEventToTarget(InputEvent input, int mode, int uid) {
        assert WindowInfosListener.current != null;
        assert uid == 10600 && mode == 2;
        if (input instanceof KeyEvent key) {
            assert key.display == 0 && key.source == 0x101 && key.code == KeyEvent.KEYCODE_BACK;
            keyEvents.add(key);
            if (key.action == KeyEvent.ACTION_DOWN) onDown.run();
            return key.action != failKind;
        }
        MotionEvent event = (MotionEvent) input;
        assert event.display == 0 && event.source == 0x1002;
        assert !event.recycled;
        events.add(event);
        if (event.action == MotionEvent.ACTION_DOWN) onDown.run();
        return event.action != failKind;
    }
    public ParceledListSlice<ResolveInfo> queryIntentActivities(Intent i, String t, long f, int u) {
        throw new AssertionError("Must not enumerate applications");
    }
    public ResolveInfo resolveIntent(Intent intent, String type, long flags, int user) {
        assert Intent.ACTION_MAIN.equals(intent.action) && Intent.CATEGORY_LAUNCHER.equals(intent.category);
        assert YUU.equals(intent.target) && intent.component == null;
        assert type == null && flags == 0 && user == 0;
        onResolve.run();
        ResolveInfo result = new ResolveInfo();
        result.activityInfo = launcher;
        return result;
    }
    public int startActivityAsUser(android.app.IApplicationThread caller, String callingPackage,
            String feature, Intent intent, String type, IBinder resultTo, String resultWho,
            int request, int flags, android.app.ProfilerInfo profiler, android.os.Bundle options, int user) {
        assert observer != null && UiAutomation.connected && WindowInfosListener.current != null;
        assert caller == null && "com.android.shell".equals(callingPackage) && feature == null;
        assert type == null && resultTo == null && resultWho == null && request == -1;
        assert flags == 0 && profiler == null && options == null && user == 0;
        assert Intent.ACTION_MAIN.equals(intent.action) && Intent.CATEGORY_LAUNCHER.equals(intent.category);
        assert intent.flags == Intent.FLAG_ACTIVITY_NEW_TASK && YUU.equals(intent.target);
        assert YUU.equals(intent.component.getPackageName()) && launcher.name.equals(intent.component.getClassName());
        launches++;
        return launchResult;
    }
    public PackageInfo getPackageInfo(String name, long flags, int user) {
        assert APP.equals(name) && flags == 0 && user == 0;
        reads++;
        PackageInfo pkg = new PackageInfo();
        pkg.applicationInfo = info;
        pkg.packageName = name;
        return pkg;
    }
    public String[] getPackagesForUid(int uid) {
        if (uid == 10500) return new String[]{YUU};
        assert uid == 10600;
        return shared ? new String[]{APP, "other.app"} : new String[]{APP};
    }
    public InstallSourceInfo getInstallSourceInfo(String name, int user) {
        if (YUU.equals(name) && user == 0) return yuuSource;
        assert APP.equals(name) && user == 0;
        return source;
    }

    private VerifyPlay(boolean landscape) {
        UiAutomation.reset(landscape);
        WindowInfosListener.foreground = new InputWindowHandle();
        WindowInfosListener.screen = new WindowInfosListener.DisplayInfo();
        WindowInfosListener.silent = false;
        for (String service : List.of("trust", "power", "window", "package", "input", "accessibility")) {
            ServiceManager.services.put(service, this);
        }
        ActivityTaskManager.service = this;
        top.isRunning = top.isVisible = top.isFocused = top.isVisibleRequested = true;
        top.numActivities = 1;
        top.taskId = 41;
        top.mode = 1;
        top.topActivity = top.baseActivity = image.activity = MAIN;
        info.uid = 10600;
        info.enabled = true;
        info.category = ApplicationInfo.CATEGORY_GAME;
        info.packageName = APP;
        info.flags = ApplicationInfo.FLAG_INSTALLED;
        source.installer = source.initiator = "com.android.vending";
        source.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        yuuSource.installer = yuuSource.initiator = "com.android.vending";
        yuuSource.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        launcher.exported = launcher.enabled = true;
        launcher.packageName = YUU;
        launcher.name = "example.Launcher";
        launcher.applicationInfo = new ApplicationInfo();
        launcher.applicationInfo.packageName = YUU;
        launcher.applicationInfo.uid = 10500;
        launcher.applicationInfo.flags = ApplicationInfo.FLAG_INSTALLED;
        launcher.applicationInfo.enabled = true;
        rotation = image.rotation = landscape ? 1 : 0;
        image.size.x = landscape ? 2670 : 1200;
        image.size.y = landscape ? 1200 : 2670;
        image.buffer.width = image.size.x;
        image.buffer.height = image.size.y;
        WindowInfosListener.screen.mLogicalSize.width = WindowInfosListener.foreground.frame.right = image.size.x;
        WindowInfosListener.screen.mLogicalSize.height = WindowInfosListener.foreground.frame.bottom = image.size.y;
    }

    private void checkPoint(int action, String expected, int release, int x1, int y1, int x2, int y2, int ms) throws Exception {
        ByteArrayOutputStream request = new ByteArrayOutputStream();
        DataOutputStream d = new DataOutputStream(request);
        d.writeByte(action);
        for (int n : new int[]{10600, 41, rotation == 1 ? 2670 : 1200,
                rotation == 1 ? 1200 : 2670, x1, y1, x2, y2, ms}) d.writeInt(n);
        d.writeUTF(APP);
        d.writeUTF(NAME);
        d.writeByte(release);
        if (action == 4) d.writeLong(System.currentTimeMillis() + holdMs);
        if (action == 2 || action == 3 || action == 6 || action == 7) {
            d.writeLong(SystemClock.elapsed + frameMs);
            d.write(controlSignature);
        }
        ByteArrayOutputStream result = new ByteArrayOutputStream();
        try {
            System.setOut(new PrintStream(result));
            System.setIn(new ByteArrayInputStream(request.toByteArray()) {
                public synchronized int read() {
                    if (result.size() == 1 && available() == (action == 4 ? 9 :
                            action == 2 || action == 3 || action == 6 || action == 7 ? 41 : 1)) {
                        assert result.size() == 1 && result.toByteArray()[0] == 48 + rotation;
                        onRelease.run();
                    }
                    return super.read();
                }
            });
            SeekerPlay.main(new String[0]);
        } finally {
            System.setIn(originalInput);
            System.setOut(originalOutput);
            assert observer == null && !HandlerThread.running && WindowInfosListener.current == null;
        }
        if (expected.endsWith("PNG")) {
            byte[] data = result.toByteArray();
            assert data.length == 44 && data[0] == expected.charAt(0)
                    && new String(data, 41, 3).equals("PNG");
            assert java.nio.ByteBuffer.wrap(data, 1, 8).getLong() == SystemClock.elapsed + 30000;
            controlSignature = Arrays.copyOfRange(data, 9, 41);
        } else {
            assert result.toString().equals(expected) : "Unexpected handset reply for " + action + ": " + result;
        }
        assert WindowInfosListener.current == null;
        assert !UiAutomation.connected && !HandlerThread.running && UiAutomation.listener == null;
        for (MotionEvent event : events) assert event.recycled;
    }
    private void check(int action, String expected, int release, int coord, int ms) throws Exception {
        int x = action == 2 || action == 3 ? coord : 0;
        checkPoint(action, expected, release, x, x, action == 3 ? 101 : x, x, ms);
    }
    private final InputStream originalInput = System.in;
    private final PrintStream originalOutput = System.out;
    private void check(int action, String expected) throws Exception {
        check(action, expected, 1, 41, action == 3 ? 96 : 0);
    }
    private void noEffects() {
        assert events.isEmpty() && keyEvents.isEmpty() && captures == 0 && signals == 0 && launches == 0;
    }

    private static AccessibilityEvent addition(int id) {
        AccessibilityEvent event = new AccessibilityEvent();
        event.type = AccessibilityEvent.TYPE_WINDOWS_CHANGED;
        event.changes = AccessibilityEvent.WINDOWS_CHANGE_ADDED;
        event.windowId = id;
        return event;
    }

    private static void testInitialWindows() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            for (int action = 1; action <= 4; action++) {
                VerifyPlay delayed = new VerifyPlay(landscape);
                AccessibilityWindowInfo game = UiAutomation.windows.remove(0);
                UiAutomation.onQuery = () -> {
                    if (UiAutomation.queries <= 3) assert UiAutomation.rootReads == 0;
                    if (UiAutomation.queries == 3) {
                        UiAutomation.listener.onAccessibilityEvent(addition(game.getId()));
                        UiAutomation.windows.add(game);
                    }
                };
                delayed.check(action, (landscape ? "1" : "0") + (action == 1 ? "PNG" : "K"));
                assert delayed.captures == (action == 1 ? 1 : 0);
                assert delayed.signals == (action == 4 ? 1 : 0);
                assert delayed.events.stream().filter(e -> e.action == 0).count()
                        == (action == 2 || action == 3 ? 1 : 0);
            }
        }
        for (int cause = 0; cause < 6; cause++) {
            VerifyPlay unsafe = new VerifyPlay(false);
            AccessibilityEvent event = addition(UiAutomation.windows.get(0).getId());
            int trigger = cause == 5 ? 2 : 1;
            boolean twice = cause == 4;
            switch (cause) {
                case 0 -> event.windowId++;
                case 1 -> event.displayId++;
                case 2 -> event.changes |= 2;
                case 3 -> event.windowId = -1;
            }
            UiAutomation.onQuery = () -> {
                if (UiAutomation.queries == trigger) {
                    UiAutomation.listener.onAccessibilityEvent(event);
                    if (twice) UiAutomation.listener.onAccessibilityEvent(event);
                }
            };
            unsafe.check(1, "0!observer_changed");
            assert UiAutomation.rootReads == 0;
            unsafe.noEffects();
        }
        VerifyPlay never = new VerifyPlay(false);
        UiAutomation.windows.clear();
        long start = SystemClock.elapsedRealtime();
        never.check(1, "0!window_empty");
        long elapsed = SystemClock.elapsedRealtime() - start;
        assert elapsed == 1000 && UiAutomation.queries <= 20 && UiAutomation.rootReads == 0;
        never.noEffects();

        VerifyPlay slow = new VerifyPlay(false);
        UiAutomation.onQuery = () -> {
            if (UiAutomation.queries == 1) SystemClock.elapsed += 1100;
        };
        slow.check(1, "0PNG");
        assert slow.captures == 1 && UiAutomation.rootReads == 2;

        for (boolean lock : new boolean[]{true, false}) {
            VerifyPlay finalQuery = new VerifyPlay(false);
            UiAutomation.windows.clear();
            UiAutomation.onQuery = () -> {
                SystemClock.elapsed += 1100;
                finalQuery.locked = lock;
            };
            finalQuery.check(1, lock ? "0!window_changed" : "0!window_empty");
            assert UiAutomation.queries == 1 && UiAutomation.rootReads == 0;
            finalQuery.noEffects();
        }

        VerifyPlay shifted = new VerifyPlay(false);
        UiAutomation.windows.clear();
        UiAutomation.onQuery = WindowInfosListener::changed;
        shifted.check(1, "0!input_changed");
        assert UiAutomation.queries == 1 && UiAutomation.rootReads == 0;
        shifted.noEffects();

        VerifyPlay lost = new VerifyPlay(false);
        UiAutomation.windows.clear();
        UiAutomation.onQuery = () -> lost.locked = true;
        lost.check(1, "0!window_changed");
        assert UiAutomation.queries == 1 && UiAutomation.rootReads == 0;
        lost.noEffects();

        VerifyPlay obstructed = new VerifyPlay(false);
        UiAutomation.windows.clear();
        UiAutomation.onQuery = () -> {
            if (UiAutomation.queries == 2) {
                AccessibilityWindowInfo overlay = new AccessibilityWindowInfo();
                overlay.type = AccessibilityWindowInfo.TYPE_SYSTEM;
                UiAutomation.windows.add(overlay);
            }
        };
        obstructed.check(1, "0!window_system");
        assert UiAutomation.queries == 2 && UiAutomation.rootReads == 0;
        obstructed.noEffects();

        VerifyPlay vanished = new VerifyPlay(false);
        UiAutomation.onQuery = () -> {
            if (UiAutomation.queries == 2) UiAutomation.windows.clear();
        };
        vanished.check(1, "0!window_changed");
        assert UiAutomation.queries == 2 && UiAutomation.rootReads == 0;
        vanished.noEffects();

        new VerifyPlay(false).check(1, "0PNG");
        for (int action : new int[]{2, 3}) {
            VerifyPlay expired = new VerifyPlay(false);
            expired.frameMs = 50;
            AccessibilityWindowInfo game = UiAutomation.windows.remove(0);
            UiAutomation.onQuery = () -> {
                if (UiAutomation.queries == 2) UiAutomation.windows.add(game);
            };
            expired.check(action, "0");
            expired.noEffects();

            VerifyPlay goneAfterDown = new VerifyPlay(false);
            goneAfterDown.onDown = () -> UiAutomation.windows.clear();
            goneAfterDown.check(action, "0");
            assert goneAfterDown.events.size() == 2 && goneAfterDown.events.get(1).action == 3;
            assert UiAutomation.queries == 4;
        }
    }

    private static void testObserverIdle() throws Exception {
        for (int action = 1; action <= 4; action++) {
            VerifyPlay busy = new VerifyPlay(false);
            UiAutomation.busy = true;
            busy.check(action, action == 1 ? "0!observer_changed" : "0");
            assert UiAutomation.queries == 0 && UiAutomation.rootReads == 0;
            busy.noEffects();

            VerifyPlay switched = new VerifyPlay(false);
            UiAutomation.onIdle = () -> switched.locked = true;
            switched.check(action, action == 1 ? "0!window_changed" : "0");
            assert UiAutomation.queries == 0 && UiAutomation.rootReads == 0;
            switched.noEffects();

            VerifyPlay duringQuery = new VerifyPlay(false);
            UiAutomation.onQuery = () -> {
                if (UiAutomation.queries == 1 && UiAutomation.listener != null) {
                    UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
                }
            };
            duringQuery.check(action, action == 1 ? "0!observer_changed" : "0");
            assert UiAutomation.queries == 1 && UiAutomation.rootReads == 0;
            duringQuery.noEffects();
        }
        VerifyPlay slow = new VerifyPlay(false);
        slow.frameMs = 100;
        UiAutomation.onIdle = () -> SystemClock.sleep(100);
        slow.check(2, "0");
        slow.noEffects();

        VerifyPlay loseBeforeRoot = new VerifyPlay(false);
        UiAutomation.onQuery = () -> {
            if (UiAutomation.queries == 2) loseBeforeRoot.top.topActivity = OTHER;
        };
        loseBeforeRoot.check(1, "0!window_changed");
        assert UiAutomation.rootReads == 0;
        loseBeforeRoot.noEffects();
        VerifyPlay loseAfterRoot = new VerifyPlay(false);
        UiAutomation.onRoot = () -> loseAfterRoot.locked = true;
        loseAfterRoot.check(1, "0!window_changed");
        assert UiAutomation.rootReads == 1;
        loseAfterRoot.noEffects();
        VerifyPlay loseBeforeSnapshot = new VerifyPlay(false);
        UiAutomation.onRoot = () -> loseBeforeSnapshot.checksUntilFocusLoss = 2;
        loseBeforeSnapshot.check(1, "0!window_changed");
        assert UiAutomation.rootReads == 1 && loseBeforeSnapshot.checksUntilFocusLoss == 0;
        loseBeforeSnapshot.noEffects();
    }

    private static void testQueuedChanges() throws Exception {
        Runnable change = () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
        VerifyPlay published = new VerifyPlay(false);
        UiAutomation.onQuery = () -> {
            if (UiAutomation.queries == 1) {
                int id = UiAutomation.windows.get(0).getId();
                Handler.pending = () -> UiAutomation.listener.onAccessibilityEvent(addition(id));
            }
        };
        published.check(1, "0PNG");
        assert Handler.pending == null;

        VerifyPlay duringCapture = new VerifyPlay(false);
        duringCapture.onScreen = () -> Handler.pending = change;
        duringCapture.check(1, "0!observer_changed");
        assert duringCapture.image.buffer.closed && Handler.pending == null;
        VerifyPlay beforeOutput = new VerifyPlay(false);
        UiAutomation.onRoot = () -> {
            if (UiAutomation.rootReads == 2) Handler.pending = change;
        };
        beforeOutput.check(1, "0!observer_changed");
        assert beforeOutput.image.buffer.closed && Handler.pending == null;
        VerifyPlay lastCheck = new VerifyPlay(false);
        UiAutomation.onRoot = () -> {
            // Post-root focus and the two final checks before PNG output.
            if (UiAutomation.rootReads == 2) lastCheck.checksUntilQueuedChange = 3;
        };
        lastCheck.check(1, "0!observer_changed");
        assert lastCheck.checksUntilQueuedChange == 0 && Handler.pending == null;
        assert lastCheck.image.buffer.closed;
        for (int action : new int[]{2, 3, 4}) {
            VerifyPlay pending = new VerifyPlay(false);
            UiAutomation.onRoot = () -> Handler.pending = change;
            pending.check(action, "0");
            pending.noEffects();
            VerifyPlay finalFocus = new VerifyPlay(false);
            if (action == 4) {
                UiAutomation.onRoot = () -> finalFocus.checksUntilQueuedChange = 2;
            } else {
                UiAutomation.onQuery = () -> {
                    if (UiAutomation.queries == 3) finalFocus.checksUntilQueuedChange = 2;
                };
            }
            finalFocus.check(action, "0");
            assert finalFocus.checksUntilQueuedChange == 0 && Handler.pending == null;
            finalFocus.noEffects();
            if (action == 4) continue;
            VerifyPlay atPress = new VerifyPlay(false);
            UiAutomation.onQuery = () -> {
                if (UiAutomation.queries == 3) Handler.pending = change;
            };
            atPress.check(action, "0");
            assert UiAutomation.queries == 3 && Handler.pending == null;
            atPress.noEffects();
            VerifyPlay afterPress = new VerifyPlay(false);
            afterPress.onDown = () -> Handler.pending = change;
            afterPress.check(action, "0");
            assert afterPress.events.size() == 2 && afterPress.events.get(1).action == MotionEvent.ACTION_CANCEL;
        }
        for (boolean rejected : new boolean[]{true, false}) {
            VerifyPlay stalled = new VerifyPlay(false);
            Handler.reject = rejected;
            Handler.blocked = !rejected;
            stalled.check(1, "0!observer_changed");
            stalled.noEffects();
            assert UiAutomation.rootReads == 0;
        }
        for (boolean lock : new boolean[]{true, false}) {
            VerifyPlay empty = new VerifyPlay(false);
            empty.nullSnapshot = true;
            empty.onScreen = () -> empty.locked = lock;
            empty.check(1, lock ? "0!window_changed" : "0!snapshot_request");
            assert empty.captures == 1;
        }
        VerifyPlay lockOnDrain = new VerifyPlay(false);
        lockOnDrain.nullSnapshot = true;
        lockOnDrain.onScreen = () -> Handler.pending = () -> lockOnDrain.locked = true;
        lockOnDrain.check(1, "0!window_changed");
        assert lockOnDrain.captures == 1 && lockOnDrain.locked;
        VerifyPlay changedEmpty = new VerifyPlay(false);
        changedEmpty.nullSnapshot = true;
        changedEmpty.onScreen = () -> changedEmpty.checksUntilQueuedChange = 2;
        changedEmpty.check(1, "0!observer_changed");
        assert changedEmpty.captures == 1 && Handler.pending == null;
    }

    private static void await(CountDownLatch latch) {
        try {
            if (!latch.await(3, TimeUnit.SECONDS)) throw new AssertionError("Missing callback");
        } catch (InterruptedException interrupted) {
            throw new AssertionError(interrupted);
        }
    }

    private static void testInFlightReport() throws Exception {
        for (int action : new int[]{1, 2, 3}) {
            VerifyPlay play = new VerifyPlay(false);
            CountDownLatch processing = new CountDownLatch(1), resume = new CountDownLatch(1);
            // Hold a changed input report inside the transform read while
            // the accessibility queue finishes processing its own marker.
            Thread report = new Thread(WindowInfosListener::report);
            play.queuedChange = () -> {
                WindowInfosListener.foreground.transform = new android.graphics.Matrix() {
                    public void getValues(float[] values) {
                        processing.countDown();
                        await(resume);
                        super.getValues(values);
                        values[2]++;
                    }
                };
                report.start();
                await(processing);
            };
            if (action == 1) {
                UiAutomation.onRoot = () -> {
                    if (UiAutomation.rootReads == 2) play.checksUntilQueuedChange = 3;
                };
            } else {
                UiAutomation.onQuery = () -> {
                    if (UiAutomation.queries == 3) play.checksUntilQueuedChange = 2;
                };
            }
            FutureTask<Void> result = new FutureTask<>(() -> {
                play.check(action, action == 1 ? "0!input_changed" : "0");
                return null;
            });
            Thread request = new Thread(result);
            request.start();
            try {
                await(processing);
                long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(1);
                while (!result.isDone() && request.getState() != Thread.State.BLOCKED
                        && System.nanoTime() < deadline) Thread.sleep(1);
            } finally {
                resume.countDown();
            }
            result.get(3, TimeUnit.SECONDS);
            report.join(3000);
            assert !report.isAlive() && play.events.isEmpty();
        }
    }

    private static void testTaskIsolation() throws Exception {
        for (int cause = 0; cause < 7; cause++) {
            VerifyPlay play = new VerifyPlay(false);
            switch (cause) {
                case 0 -> play.top.numActivities = 3;
                case 1 -> play.top.isTopActivityTransparent = true;
                case 2 -> play.top.isActivityStackTransparent = true;
                case 3 -> play.top.isFocused = false;
                case 4 -> play.top.isVisibleRequested = false;
                case 5 -> play.top.baseActivity = new ComponentName(APP, "OtherActivity");
                case 6 -> play.top.numActivities = 0;
            }
            play.check(0, "0K"); // identity only
            play.check(1, "!task_isolation");
            play.check(2, "");
            play.check(3, "");
            play.noEffects();
        }
        // Two opaque same-package activities (e.g. MainActivity + in-game AdActivity)
        // are allowed while stack depth stays constant, and a stack depth change
        // between capture and gesture invalidates the frame.
        VerifyPlay adStack = new VerifyPlay(false);
        adStack.top.numActivities = 2;
        adStack.top.baseActivity = new ComponentName(APP, "MainActivity");
        adStack.check(5, "0C");
        adStack.check(1, "0PNG");
        adStack.check(2, "0K");
        assert adStack.events.size() == 2;
        VerifyPlay adStackDrop = new VerifyPlay(false);
        adStackDrop.top.numActivities = 2;
        adStackDrop.top.baseActivity = new ComponentName(APP, "MainActivity");
        adStackDrop.check(1, "0PNG");
        adStackDrop.top.numActivities = 1;
        adStackDrop.top.baseActivity = MAIN;
        adStackDrop.check(2, "0");
        assert adStackDrop.events.isEmpty();
        // A 2-activity stack whose baseActivity belongs to another package is denied.
        VerifyPlay foreignBase = new VerifyPlay(false);
        foreignBase.top.numActivities = 2;
        foreignBase.top.baseActivity = OTHER;
        foreignBase.check(1, "");
        foreignBase.noEffects();
        for (int flag : new int[]{0x2000, 0x100000}) {
            VerifyPlay play = new VerifyPlay(false);
            WindowInfosListener.foreground.layoutParamsFlags = flag;
            play.check(1, "!input_geometry");
            play.check(2, "");
            play.noEffects();
        }
        for (int stage = 0; stage < 3; stage++) {
            VerifyPlay changed = new VerifyPlay(false);
            Runnable split = () -> changed.top.numActivities = 2;
            if (stage == 0) UiAutomation.onIdle = split;
            else {
                if (stage == 2) UiAutomation.windows.clear();
                UiAutomation.onQuery = split;
            }
            changed.check(1, "0!task_isolation");
            assert UiAutomation.rootReads == 0;
            changed.noEffects();
        }
        VerifyPlay stack = new VerifyPlay(false);
        stack.onScreen = () -> stack.top.numActivities++;
        stack.check(1, "0!task_isolation");
        assert stack.image.buffer.closed && stack.image.buffer.scaled == 0;
        VerifyPlay changed = new VerifyPlay(false);
        changed.check(1, "0PNG");
        changed.onDown = () -> changed.top.isTopActivityTransparent = true;
        changed.check(3, "0");
        assert changed.events.size() == 2 && changed.events.get(1).action == MotionEvent.ACTION_CANCEL;
    }

    private static void testSnapshotOpacity() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            VerifyPlay solid = new VerifyPlay(landscape);
            solid.image.translucent = true;
            solid.image.buffer.width /= 2;
            solid.image.buffer.height /= 2;
            solid.check(1, landscape ? "1PNG" : "0PNG");
            assert solid.image.buffer.closed && solid.image.buffer.scaled == 1;
            for (boolean flagged : new boolean[]{true, false}) {
                int size = 1200 * 2670;
                for (int index : new int[]{0, size / 2 + 11, size - 1}) {
                    VerifyPlay hole = new VerifyPlay(landscape);
                    hole.image.translucent = flagged;
                    hole.image.buffer.transparentPixel = index;
                    hole.image.buffer.alpha = index == 0 ? 0 : 254;
                    hole.check(1, landscape ? "1!snapshot_alpha" : "0!snapshot_alpha");
                    assert hole.image.buffer.closed && hole.image.buffer.scaled == 0;
                }
            }
        }
        for (int format : new int[]{HardwareBuffer.RGB_565, HardwareBuffer.RGBX_8888}) {
            VerifyPlay rgb = new VerifyPlay(false);
            rgb.image.buffer.format = format;
            rgb.check(1, "0!snapshot_format");
            assert rgb.image.buffer.closed && rgb.image.buffer.rows == 0 && rgb.image.buffer.scaled == 0;
        }
        for (int cause = 0; cause < 7; cause++) {
            VerifyPlay invalid = new VerifyPlay(false);
            invalid.image.translucent = true;
            HardwareBuffer b = invalid.image.buffer;
            switch (cause) {
                case 0 -> b.lostAlpha = true;
                case 1 -> b.droppedOnCopy = true;
                case 2 -> b.format = HardwareBuffer.RGB_565;
                case 3 -> b.width = 0;
                case 4 -> b.height = Integer.MAX_VALUE;
                case 5 -> b.width /= 2;
                case 6 -> b.format = 99;
            }
            invalid.check(1, "0!snapshot_format");
            assert b.closed && b.scaled == 0 && b.rows == 0;
        }
    }

    // A real accessibility update and an unresolved local callback barrier
    // are both post-binding denials. Neither is evidence about screen content.
    private static void testBoundPreflight(boolean landscape) throws Exception {
        String denied = (landscape ? "1" : "0") + "!observer_changed";
        for (int kind : new int[]{AccessibilityEvent.TYPE_WINDOWS_CHANGED,
                AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED,
                AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED,
                AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED}) {
            VerifyPlay changed = new VerifyPlay(landscape);
            UiAutomation.onRoot = () -> {
                AccessibilityEvent event = new AccessibilityEvent();
                event.type = kind;
                event.windowId = UiAutomation.windows.get(0).getId();
                Handler.pending = () -> UiAutomation.listener.onAccessibilityEvent(event);
            };
            changed.check(5, denied);
            assert UiAutomation.rootReads == 1 && Handler.pending == null;
            changed.noEffects();
        }
        for (boolean blocked : new boolean[]{true, false}) {
            VerifyPlay stalled = new VerifyPlay(landscape);
            UiAutomation.onRoot = () -> {
                Handler.blocked = blocked;
                Handler.reject = !blocked;
            };
            stalled.check(5, denied);
            assert UiAutomation.rootReads == 1;
            stalled.noEffects();
        }
    }

    private static void testPreflight() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            testBoundPreflight(landscape);
            VerifyPlay clean = new VerifyPlay(landscape);
            clean.check(5, landscape ? "1C" : "0C");
            assert UiAutomation.rootReads == 1;
            clean.noEffects();
        }
        VerifyPlay busy = new VerifyPlay(false);
        UiAutomation.busy = true;
        busy.check(5, "0!observer_busy");
        assert UiAutomation.queries == 0 && UiAutomation.rootReads == 0;
        busy.noEffects();
        VerifyPlay initial = new VerifyPlay(false);
        UiAutomation.onQuery = () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
        initial.check(5, "0!observer_initial");
        assert UiAutomation.queries == 1 && UiAutomation.rootReads == 0;
        initial.noEffects();
        VerifyPlay moved = new VerifyPlay(false);
        UiAutomation.onIdle = WindowInfosListener::changed;
        moved.check(5, "0!input_changed");
        assert UiAutomation.queries == 0 && UiAutomation.rootReads == 0;
        moved.noEffects();
        VerifyPlay locked = new VerifyPlay(false);
        UiAutomation.onIdle = () -> locked.locked = true;
        locked.check(5, "0!window_changed");
        assert UiAutomation.queries == 0 && UiAutomation.rootReads == 0;
        locked.noEffects();
        VerifyPlay denied = new VerifyPlay(false);
        denied.check(5, "0", 0, 0, 0);
        denied.check(5, "", 1, 0, 1);
        denied.locked = true;
        denied.check(5, "");
        assert UiAutomation.rootReads == 0;
        denied.noEffects();
        VerifyPlay obscured = new VerifyPlay(false);
        obscured.top.numActivities = 3;
        obscured.check(5, "!task_isolation");
        assert UiAutomation.rootReads == 0;
        obscured.noEffects();
        VerifyPlay missing = new VerifyPlay(false);
        WindowInfosListener.silent = true;
        missing.check(5, "!input_timeout");
        assert UiAutomation.rootReads == 0;
        missing.noEffects();
        VerifyPlay embedded = new VerifyPlay(false);
        AccessibilityNodeInfo escapingBanner = webView(0, 2470, 1200, 2670);
        AccessibilityNodeInfo escapingChild = new AccessibilityNodeInfo();
        escapingChild.left = 0;
        escapingChild.top = 100;
        escapingChild.right = 1200;
        escapingChild.bottom = 300;
        escapingBanner.child = escapingChild;
        UiAutomation.root.child = escapingBanner;
        embedded.check(5, "0!controls_embedded");
        embedded.check(1, "0!controls_policy");
        escapingBanner.password = true;
        embedded.check(5, "0!controls_policy");
        embedded.noEffects();
        VerifyPlay limit = new VerifyPlay(false);
        UiAutomation.root.text = "x".repeat(2049);
        limit.check(5, "0!controls_limit");
        limit.check(1, "0!controls_policy");
        UiAutomation.root.text = "Open Browser";
        limit.check(5, "0!controls_policy");
        UiAutomation.root.text = "Play";
        UiAutomation.root.child = UiAutomation.root;
        limit.check(5, "0!controls_limit");
        limit.noEffects();
        VerifyPlay late = new VerifyPlay(false);
        UiAutomation.onRoot = () -> late.checksUntilQueuedChange = 2;
        late.check(5, "0!observer_changed");
        late.noEffects();
        VerifyPlay changed = new VerifyPlay(false);
        UiAutomation.onRoot = WindowInfosListener::changed;
        changed.check(5, "0!input_changed");
        changed.noEffects();
    }

    private static AccessibilityNodeInfo webView(int left, int top, int right, int bottom) {
        AccessibilityNodeInfo node = new AccessibilityNodeInfo();
        node.className = "android.webkit.WebView";
        node.left = left;
        node.top = top;
        node.right = right;
        node.bottom = bottom;
        return node;
    }

    private static void testBottomBannerWebView() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            String prefix = landscape ? "1" : "0";
            int w = landscape ? 2670 : 1200;
            int h = landscape ? 1200 : 2670;
            int bannerTop = landscape ? 1020 : 2470;
            int maskTop = (bannerTop - 8) & ~1;
            int limitY = maskTop - 24;

            // Plain board without WebView never redacts pixels.
            Bitmap.resetTracking();
            VerifyPlay plain = new VerifyPlay(landscape);
            plain.check(1, prefix + "PNG");
            assert Bitmap.copyRedactedFrom == -1 && Bitmap.previewRedactedFrom == -1;

            // Valid bottom-edge banner WebView redacts on-device and excludes touch.
            for (int scaleMode = 0; scaleMode < 3; scaleMode++) {
                Bitmap.resetTracking();
                VerifyPlay banner = new VerifyPlay(landscape);
                if (scaleMode == 1) {
                    banner.image.buffer.width = w / 2;
                    banner.image.buffer.height = h / 2;
                } else if (scaleMode == 2) {
                    banner.image.buffer.width = (w * 4) / 5;
                    banner.image.buffer.height = (h * 4) / 5;
                    Bitmap.previewImmutable = true;
                }
                AccessibilityNodeInfo ad = webView(0, bannerTop, w, h);
                AccessibilityNodeInfo creative = new AccessibilityNodeInfo();
                creative.text = "Download Wallet PayPal";
                creative.left = 0;
                creative.top = bannerTop;
                creative.right = w;
                creative.bottom = h + 40; // bottom-clipped DOM child
                ad.child = creative;
                UiAutomation.root.child = ad;
                banner.check(5, prefix + "C");
                banner.noEffects();
                banner.check(1, prefix + "PNG");
                int expectedCopyFrom = Math.max(0, (int) (((long) maskTop * banner.image.buffer.height) / h) - 2);
                assert Bitmap.copyRedactedFrom == expectedCopyFrom
                        && Bitmap.copyRedactedTo == banner.image.buffer.height - 1;
                assert Bitmap.previewRedactedFrom == maskTop / 2
                        && Bitmap.previewRedactedTo == h / 2 - 1;
                banner.check(4, prefix + "K");
                // Harmless inner DOM text change inside fixed-bounds banner stays valid.
                creative.text = "Install Bank App";
                banner.checkPoint(2, prefix + "K", 1, 200, limitY - 1, 200, limitY - 1, 0);
                assert banner.events.size() == 2;
                banner.events.clear();
                // Any tap or swipe at or below touchLimitY() is blocked before DOWN.
                banner.checkPoint(2, prefix, 1, 200, limitY, 200, limitY, 0);
                banner.checkPoint(2, prefix, 1, 200, maskTop, 200, maskTop, 0);
                banner.checkPoint(2, prefix, 1, 200, bannerTop + 10, 200, bannerTop + 10, 0);
                banner.checkPoint(3, prefix, 1, 200, 100, 200, limitY, 120);
                banner.checkPoint(3, prefix, 1, 200, limitY, 200, 100, 120);
                assert banner.events.isEmpty();
                // Swipe strictly above touchLimitY() succeeds.
                banner.checkPoint(3, prefix + "K", 1, 200, 100, 200, limitY - 1, 120);
                assert banner.events.size() > 2;
            }

            // Visible descendant extending higher inside the strip tightens maskTop.
            Bitmap.resetTracking();
            VerifyPlay tighter = new VerifyPlay(landscape);
            AccessibilityNodeInfo ad = webView(0, bannerTop, w, h);
            AccessibilityNodeInfo child = new AccessibilityNodeInfo();
            child.left = 0;
            child.top = bannerTop - 40;
            child.right = w;
            child.bottom = h;
            ad.child = child;
            UiAutomation.root.child = ad;
            tighter.check(1, prefix + "PNG");
            int tightMask = (bannerTop - 48) & ~1;
            assert Bitmap.previewRedactedFrom == tightMask / 2;

            // Off-screen invisible DOM descendant inside clipped bottom WebView is allowed.
            Bitmap.resetTracking();
            VerifyPlay clipped = new VerifyPlay(landscape);
            AccessibilityNodeInfo clippedAd = webView(0, bannerTop, w, h);
            AccessibilityNodeInfo hiddenDom = new AccessibilityNodeInfo();
            hiddenDom.visible = false;
            hiddenDom.left = 0;
            hiddenDom.top = 0;
            hiddenDom.right = w;
            hiddenDom.bottom = 200;
            clippedAd.child = hiddenDom;
            UiAutomation.root.child = clippedAd;
            clipped.check(5, prefix + "C");
            clipped.check(1, prefix + "PNG");

            // Non-opaque pixel inside banner strip is still rejected before redaction.
            Bitmap.resetTracking();
            VerifyPlay alphaHole = new VerifyPlay(landscape);
            UiAutomation.root.child = webView(0, bannerTop, w, h);
            alphaHole.image.buffer.transparentPixel = w * h - 1;
            alphaHole.image.buffer.alpha = 254;
            alphaHole.check(1, prefix + "!snapshot_alpha");
            assert alphaHole.image.buffer.scaled == 0 && Bitmap.copyRedactedFrom == -1;
        }

        // Changing banner bounds, adding/removing banner, or changing game controls invalidates frame.
        Bitmap.resetTracking();
        VerifyPlay resize = new VerifyPlay(false);
        AccessibilityNodeInfo ad = webView(0, 2470, 1200, 2670);
        AccessibilityNodeInfo gameBtn = new AccessibilityNodeInfo();
        gameBtn.text = "Play";
        UiAutomation.root.childList = List.of(gameBtn, ad);
        resize.check(1, "0PNG");
        ad.top = 2450;
        resize.checkPoint(2, "0", 1, 200, 400, 200, 400, 0);
        ad.top = 2470;
        gameBtn.text = "Exit";
        resize.checkPoint(2, "0", 1, 200, 400, 200, 400, 0);
        gameBtn.text = "Play";
        UiAutomation.root.childList = List.of(gameBtn);
        resize.checkPoint(2, "0", 1, 200, 400, 200, 400, 0);
        assert resize.events.isEmpty();

        // Sensitive sibling AFTER bottom banner WebView still fails closed.
        VerifyPlay sensitiveSibling = new VerifyPlay(false);
        AccessibilityNodeInfo checkout = new AccessibilityNodeInfo();
        checkout.text = "Checkout";
        UiAutomation.root.childList = List.of(webView(0, 2470, 1200, 2670), checkout);
        sensitiveSibling.check(5, "0!controls_policy");
        sensitiveSibling.check(1, "0!controls_policy");
        sensitiveSibling.noEffects();

        // Hidden zero-size placeholder WebView (e.g. inactive ad ViewSwitcher slot)
        // is allowed when invisible with no visible/sensitive descendants.
        Bitmap.resetTracking();
        VerifyPlay placeholder = new VerifyPlay(false);
        AccessibilityNodeInfo emptyWv = webView(0, 0, 0, 0);
        emptyWv.visible = false;
        AccessibilityNodeInfo emptyChild = new AccessibilityNodeInfo();
        emptyChild.visible = false;
        emptyChild.text = "Download Wallet";
        emptyWv.child = emptyChild;
        UiAutomation.root.child = emptyWv;
        placeholder.check(5, "0C");
        placeholder.check(1, "0PNG");
        assert Bitmap.copyRedactedFrom == -1 && Bitmap.previewRedactedFrom == -1;
        // A visible non-empty child inside a hidden placeholder WebView fails closed.
        emptyChild.visible = true;
        placeholder.check(5, "0!controls_embedded");
        placeholder.check(1, "0!controls_policy");
        // An editable/password child inside a hidden placeholder fails closed.
        emptyChild.visible = false;
        emptyChild.password = true;
        placeholder.check(5, "0!controls_policy");

        // Visible non-banner WebView with zero children or only invisible/empty children
        // (e.g. uninitialized Chromium tree or hidden-from-accessibility canvas) fails closed.
        VerifyPlay emptyVisible = new VerifyPlay(false);
        UiAutomation.root.child = webView(0, 0, 1200, 2670);
        emptyVisible.check(5, "0!controls_embedded");
        emptyVisible.check(1, "0!controls_policy");
        emptyVisible.noEffects();
        VerifyPlay invisibleChildWv = new VerifyPlay(false);
        AccessibilityNodeInfo wvInv = webView(0, 0, 1200, 2670);
        AccessibilityNodeInfo invChild = new AccessibilityNodeInfo();
        invChild.visible = false;
        wvInv.child = invChild;
        UiAutomation.root.child = wvInv;
        invisibleChildWv.check(5, "0!controls_embedded");
        invisibleChildWv.check(1, "0!controls_policy");
        invisibleChildWv.noEffects();

        // Non-banner visible in-game WebView (e.g. fullscreen interstitial or MREC ad)
        // passes when it exposes visible DOM children, clears input/secret guards,
        // and allows read-only selectable text (ACTION_SET_SELECTION) and ad copy like
        // "In-app purchases" / "Open in browser".
        Bitmap.resetTracking();
        VerifyPlay interstitial = new VerifyPlay(false);
        AccessibilityNodeInfo fullWv = webView(0, 0, 1200, 2670);
        fullWv.focused = true;
        AccessibilityNodeInfo closeBtn = new AccessibilityNodeInfo();
        closeBtn.text = "Close - In-app purchases";
        closeBtn.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x20000, null));
        closeBtn.left = 1080;
        closeBtn.top = 80;
        closeBtn.right = 1160;
        closeBtn.bottom = 160;
        fullWv.child = closeBtn;
        UiAutomation.root.child = fullWv;
        interstitial.check(5, "0C");
        interstitial.check(1, "0PNG");
        assert Bitmap.copyRedactedFrom == -1 && Bitmap.previewRedactedFrom == -1;
        interstitial.checkPoint(2, "0K", 1, 1120, 120, 1120, 120, 0);
        assert interstitial.events.size() == 2;
        // Credentials, secrets, OTPs, emails, editable/password/text-edit controls
        // inside a non-banner WebView still fail closed with controls_policy.
        for (int cause = 0; cause < 10; cause++) {
            VerifyPlay badInterstitial = new VerifyPlay(false);
            AccessibilityNodeInfo wv = webView(0, 0, 1200, 2670);
            AccessibilityNodeInfo inner = new AccessibilityNodeInfo();
            wv.child = inner;
            UiAutomation.root.child = wv;
            switch (cause) {
                case 0 -> inner.text = "Enter Password";
                case 1 -> inner.text = "user@example.invalid";
                case 2 -> inner.text = "123456 OTP";
                case 3 -> inner.text = "Credit Card";
                case 4 -> inner.password = true;
                case 5 -> inner.editable = true;
                case 6 -> inner.sensitive = true;
                case 7 -> inner.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x200000, null));
                case 8 -> inner.className = "android.widget.EditText";
                case 9 -> inner.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x01020054, null));
            }
            badInterstitial.check(5, "0!controls_policy");
            badInterstitial.check(1, "0!controls_policy");
            badInterstitial.noEffects();
        }

        // Non-banner geometries cannot use bottom-banner redaction; secret text inside
        // them fails closed with controls_policy.
        int[][] nonBannerRects = {
            {0, 0, 1200, 2670},     // fullscreen interstitial
            {0, 0, 1200, 200},      // top strip
            {0, 2135, 1200, 2670},  // >20% height (minBannerTop is 2136)
            {0, 2140, 1200, 2389},  // floating above bottom anchor (height - 280 = 2390)
            {-1, 2470, 1200, 2670}, // outside left edge
            {0, 2470, 1201, 2670},  // outside right edge
            {0, 2470, 1200, 2671},  // outside bottom edge
        };
        for (int[] rect : nonBannerRects) {
            VerifyPlay bad = new VerifyPlay(false);
            AccessibilityNodeInfo wv = webView(rect[0], rect[1], rect[2], rect[3]);
            AccessibilityNodeInfo secret = new AccessibilityNodeInfo();
            secret.text = "Password";
            wv.child = secret;
            UiAutomation.root.child = wv;
            bad.check(5, "0!controls_policy");
            bad.check(1, "0!controls_policy");
            bad.noEffects();
        }
        // Landscape >20% height does not redact; secret child fails closed.
        VerifyPlay badLand = new VerifyPlay(true);
        AccessibilityNodeInfo landWv = webView(0, 959, 2670, 1200);
        AccessibilityNodeInfo landChild = new AccessibilityNodeInfo();
        landChild.text = "Password";
        landWv.child = landChild;
        UiAutomation.root.child = landWv;
        badLand.check(5, "1!controls_policy");
        badLand.check(1, "1!controls_policy");
        badLand.noEffects();

        // Root node itself can never be a WebView, even with bottom bounds and benign text.
        VerifyPlay rootWeb = new VerifyPlay(false);
        AccessibilityNodeInfo rWv = webView(0, 2470, 1200, 2670);
        AccessibilityNodeInfo rChild = new AccessibilityNodeInfo();
        rChild.text = "Play";
        rWv.child = rChild;
        UiAutomation.root = rWv;
        rootWeb.check(5, "0!controls_embedded");
        rootWeb.check(1, "0!controls_policy");
        rootWeb.noEffects();

        // Visible descendant escaping above minBannerTop fails closed.
        VerifyPlay escaping = new VerifyPlay(false);
        AccessibilityNodeInfo parentAd = webView(0, 2470, 1200, 2670);
        AccessibilityNodeInfo tallChild = new AccessibilityNodeInfo();
        tallChild.left = 0;
        tallChild.top = 2000;
        tallChild.right = 1200;
        tallChild.bottom = 2670;
        parentAd.child = tallChild;
        UiAutomation.root.child = parentAd;
        escaping.check(5, "0!controls_embedded");
        escaping.check(1, "0!controls_policy");
        escaping.noEffects();

        // Two sibling bottom banner WebViews and a nested WebView tighten maskTop to the highest edge.
        Bitmap.resetTracking();
        VerifyPlay dual = new VerifyPlay(false);
        AccessibilityNodeInfo adA = webView(0, 2500, 1200, 2670);
        AccessibilityNodeInfo adB = webView(0, 2460, 1200, 2670);
        AccessibilityNodeInfo nested = webView(0, 2440, 1200, 2670);
        adA.child = nested;
        UiAutomation.root.childList = List.of(adA, adB);
        dual.check(5, "0C");
        dual.check(1, "0PNG");
        assert Bitmap.previewRedactedFrom == ((2440 - 8) & ~1) / 2;

        // Hidden bottom-edge WebView still gets redacted (fail-closed masking).
        Bitmap.resetTracking();
        VerifyPlay hiddenBottom = new VerifyPlay(false);
        AccessibilityNodeInfo hidAd = webView(0, 2470, 1200, 2670);
        hidAd.visible = false;
        UiAutomation.root.child = hidAd;
        hiddenBottom.check(1, "0PNG");
        assert Bitmap.previewRedactedFrom == ((2470 - 8) & ~1) / 2;

        // A banner appearing mid-capture invalidates the screenshot.
        Bitmap.resetTracking();
        VerifyPlay midAppear = new VerifyPlay(false);
        midAppear.onScreen = () -> UiAutomation.root.child = webView(0, 2470, 1200, 2670);
        midAppear.check(1, "0!controls_changed");
        assert midAppear.image.buffer.closed;

        // Focused bottom WebView and any sensitive/editable/wrong-pkg descendant inside
        // a bottom banner WebView always fail closed (even with benign text).
        for (int cause = 0; cause < 14; cause++) {
            VerifyPlay badNode = new VerifyPlay(false);
            AccessibilityNodeInfo wv = webView(0, 2470, 1200, 2670);
            AccessibilityNodeInfo inner = new AccessibilityNodeInfo();
            inner.left = 0;
            inner.top = 2470;
            inner.right = 1200;
            inner.bottom = 2670;
            inner.text = "Play";
            wv.child = inner;
            UiAutomation.root.child = wv;
            String expected = "0!controls_policy";
            switch (cause) {
                case 0 -> wv.focused = true;
                case 1 -> wv.accessibilityFocused = true;
                case 2 -> inner.password = true;
                case 3 -> inner.editable = true;
                case 4 -> inner.sensitive = true;
                case 5 -> inner.focused = true;
                case 6 -> inner.accessibilityFocused = true;
                case 7 -> inner.className = "android.widget.EditText";
                case 8 -> inner.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x200000, null));
                case 9 -> wv.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x8000, null));
                case 10 -> inner.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x10000, null));
                case 11 -> inner.className = "android.widget.AutoCompleteTextView";
                case 12 -> inner.actions.add(new AccessibilityNodeInfo.AccessibilityAction(0x01020054, null));
                case 13 -> { inner.pkg = "other.app"; expected = "0!controls_owner"; }
            }
            badNode.check(5, expected);
            badNode.check(1, expected);
            badNode.noEffects();
        }
        Bitmap.resetTracking();
    }

    private static void testReturnProof() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            String prefix = landscape ? "1" : "0";
            VerifyPlay play = new VerifyPlay(landscape);
            play.check(1, prefix + "PNG");
            play.check(7, prefix + "R");
            assert play.launches == 1;
            assert play.keyEvents.isEmpty() && play.events.isEmpty() && play.captures == 1 && play.signals == 0;
            for (int i = 0; i < 9; i++) {
                VerifyPlay denied = new VerifyPlay(landscape);
                switch (i) {
                    case 0 -> denied.launcher.packageName = "other.app";
                    case 1 -> denied.launcher.exported = false;
                    case 2 -> denied.launcher.applicationInfo.uid = 10600;
                    case 3 -> denied.launcher.applicationInfo.flags |= ApplicationInfo.FLAG_DEBUGGABLE;
                    case 4 -> denied.yuuSource.initiator = "other.store";
                    case 5 -> denied.onResolve = () -> UiAutomation.root.text = "Sign in";
                    case 6 -> denied.onResolve = () -> denied.locked = true;
                    case 7 -> denied.onResolve = () -> WindowInfosListener.changed();
                    case 8 -> denied.onResolve = () -> SystemClock.elapsed += 30001;
                }
                denied.check(7, prefix);
                denied.noEffects();
            }
            VerifyPlay failed = new VerifyPlay(landscape);
            failed.launchResult = -1;
            failed.check(7, prefix);
            assert failed.launches == 1;
            VerifyPlay stale = new VerifyPlay(landscape);
            UiAutomation.root.text = "Changed";
            stale.check(7, prefix);
            stale.noEffects();
            VerifyPlay expired = new VerifyPlay(landscape);
            expired.frameMs = 0;
            expired.check(7, prefix);
            expired.noEffects();
            VerifyPlay invalid = new VerifyPlay(landscape);
            invalid.checkPoint(7, "", 1, 10, 0, 0, 0, 0);
            invalid.noEffects();
        }
    }

    private static void testBackKey() throws Exception {
        for (boolean landscape : new boolean[]{false, true}) {
            String prefix = landscape ? "1" : "0";
            VerifyPlay play = new VerifyPlay(landscape);
            play.check(1, prefix + "PNG");
            play.check(6, prefix + "K");
            assert play.keyEvents.size() == 2
                    && play.keyEvents.get(0).action == KeyEvent.ACTION_DOWN
                    && play.keyEvents.get(0).flags == 0
                    && play.keyEvents.get(1).action == KeyEvent.ACTION_UP
                    && play.keyEvents.get(1).flags == 0;
            // Non-zero coordinates are rejected by valid() before reading release.
            VerifyPlay badCoords = new VerifyPlay(landscape);
            badCoords.checkPoint(6, "", 1, 10, 0, 0, 0, 0);
            badCoords.noEffects();
            // Stale controls or expired frame never inject KEYCODE_BACK.
            VerifyPlay stale = new VerifyPlay(landscape);
            UiAutomation.root.text = "Changed";
            stale.check(6, prefix);
            stale.noEffects();
            VerifyPlay expired = new VerifyPlay(landscape);
            expired.frameMs = 0;
            expired.check(6, prefix);
            expired.noEffects();
            // Focus/control change between DOWN and UP sends a CANCELED UP instead of committing.
            VerifyPlay interrupted = new VerifyPlay(landscape);
            interrupted.onDown = () -> UiAutomation.root.text = "Changed";
            interrupted.check(6, prefix);
            assert interrupted.keyEvents.size() == 2
                    && interrupted.keyEvents.get(0).action == KeyEvent.ACTION_DOWN
                    && interrupted.keyEvents.get(1).action == KeyEvent.ACTION_UP
                    && (interrupted.keyEvents.get(1).flags & KeyEvent.FLAG_CANCELED) != 0;
        }
    }

    public static void main(String[] args) throws Exception {
        testReturnProof();
        testBackKey();
        testBottomBannerWebView();
        testPreflight();
        testInitialWindows();
        testObserverIdle();
        testInFlightReport();
        testQueuedChanges();
        testTaskIsolation();
        testSnapshotOpacity();
        VerifyPlay device = new VerifyPlay(false);
        device.check(0, "0K");
        device.safe = true;
        device.check(1, "");
        device.safe = false;
        device.keyguard = true;
        device.check(2, "");
        device.keyguard = false;
        device.locked = true;
        device.check(3, "");
        device.locked = false;
        device.interactive = false;
        device.check(4, "");
        device.interactive = true;
        ActivityManager.user = 10;
        device.check(2, "");
        ActivityManager.user = 0;
        device.top.isVisible = false;
        device.check(1, "");
        device.top.isVisible = true;
        device.top.baseActivity = OTHER;
        device.check(1, "");
        device.top.baseActivity = MAIN;
        device.top.mode = 6;
        device.check(2, "");
        device.top.mode = 1;
        device.top.topActivity = OTHER;
        device.check(1, "");
        device.top.topActivity = MAIN;
        device.top.taskId++;
        device.check(2, "");
        device.top.taskId--;
        device.top.userId = 10;
        device.check(3, "");
        device.top.userId = 0;
        device.top.displayId = 2;
        device.check(1, "");
        device.top.displayId = 0;
        assert device.reads == 2;
        device.info.uid++;
        device.check(2, "N");
        device.info.uid--;
        device.shared = true;
        device.check(3, "N");
        device.shared = false;
        device.info.category = -1;
        device.check(1, "N");
        device.info.category = 0;
        device.info.enabled = false;
        device.check(2, "N");
        device.info.enabled = true;
        for (int flag : new int[]{1, 2, 1 << 7, 1 << 8, 1 << 30}) {
            device.info.flags |= flag;
            device.check(1, "N");
            device.info.flags &= ~flag;
        }
        device.source.installer = "not.play";
        device.check(2, "N");
        device.source.installer = "com.android.vending";
        device.source.initiator = "not.play";
        device.check(1, "N");
        device.source.initiator = "com.android.vending";
        device.source.source = 3;
        device.check(1, "N");
        device.source.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        device.check(9, "");
        device.check(2, "0", 0, 100, 0);
        device.check(2, "", 1, -2, 0);
        device.check(2, "", 1, 1200, 0);
        device.check(3, "", 1, 42, 1001);
        device.check(3, "", 1, 42, 79);
        device.check(3, "", 1, 101, 100);
        device.noEffects();

        for (int action = 1; action <= 4; action++) {
            for (int cause = 0; cause < 6; cause++) {
                VerifyPlay switched = new VerifyPlay(false);
                switched.onRelease = switch (cause) {
                    case 0 -> () -> switched.locked = true;
                    case 1 -> () -> switched.rotation = 2;
                    case 2 -> () -> switched.top.topActivity = OTHER;
                    case 3 -> () -> switched.top.taskId++;
                    case 4 -> () -> switched.info.enabled = false;
                    default -> () -> SystemClock.elapsed += 13000;
                };
                switched.check(action, "0");
                switched.noEffects();
            }
        }
        for (boolean landscape : new boolean[]{false, true}) {
            VerifyPlay play = new VerifyPlay(landscape);
            String prefix = landscape ? "1" : "0";
            play.check(1, prefix + "PNG");
            assert play.captures == 1 && play.image.buffer.closed;
            assert Bitmap.width == play.image.size.x / 2 && Bitmap.height == play.image.size.y / 2;
            play.check(4, prefix + "K");
            assert play.signals == 1 && play.events.isEmpty();
            play.check(2, prefix + "K");
            assert play.events.size() == 2 && play.events.get(0).action == 0
                    && play.events.get(1).action == 1 && play.events.get(1).x == 41;
            play.events.clear();
            play.check(3, prefix + "K");
            assert play.events.size() > 2 && play.events.get(1).action == 2;
            MotionEvent up = play.events.get(play.events.size()-1);
            assert up.action == 1 && up.time - up.down == 96 && up.x == 101;
        }
        new VerifyPlay(false).check(1, "0PNG");
        for (int cause = 0; cause < 8; cause++) {
            VerifyPlay play = new VerifyPlay(false);
            switch (cause) {
                case 0 -> play.image.real = false;
                case 1 -> play.image.activity = OTHER;
                case 2 -> play.image.rotation = 2;
                case 3 -> play.image.size.x--;
                case 4 -> play.onScreen = () -> play.keyguard = true;
                case 5 -> play.image.buffer = null;
                case 6 -> play.image.ime = true;
                case 7 -> play.image.buffer.usage = HardwareBuffer.USAGE_PROTECTED_CONTENT;
            }
            play.check(1, switch (cause) {
                case 0, 5, 6, 7 -> "0!snapshot_policy";
                case 4 -> "0!window_changed";
                default -> "0!snapshot_identity";
            });
            assert play.image.buffer == null || play.image.buffer.closed;
        }
        VerifyPlay interrupted = new VerifyPlay(false);
        interrupted.onDown = () -> interrupted.top.topActivity = OTHER;
        interrupted.check(3, "0");
        assert interrupted.events.size() == 2 && interrupted.events.get(1).action == 3;
        VerifyPlay rejected = new VerifyPlay(false);
        rejected.failKind = 2;
        rejected.check(3, "0");
        assert rejected.events.size() == 3 && rejected.events.get(2).action == 3;
        VerifyPlay missing = new VerifyPlay(false);
        WindowInfosListener.silent = true;
        missing.check(1, "!input_timeout");
        missing.check(2, "");
        missing.noEffects();
        VerifyPlay fragmented = new VerifyPlay(false);
        WindowInfosListener.foreground.touchableRegion.rectangles = 4097;
        fragmented.check(1, "!input_geometry");
        fragmented.noEffects();
        VerifyPlay transition = new VerifyPlay(false);
        transition.onScreen = () -> {
            WindowInfosListener.foreground.transform.translation++;
            WindowInfosListener.report();
        };
        transition.check(1, "0!input_changed");
        assert transition.image.buffer.closed;
        VerifyPlay observerChange = new VerifyPlay(false);
        observerChange.onScreen = () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
        observerChange.check(1, "0!observer_changed");
        assert observerChange.image.buffer.closed;
        for (boolean uiEvent : new boolean[]{true, false}) {
            Runnable notify = uiEvent
                    ? () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent())
                    : WindowInfosListener::changed;
            VerifyPlay privateControl = new VerifyPlay(false);
            UiAutomation.root.password = true;
            privateControl.onDetach = notify;
            privateControl.check(1, "0!controls_policy");
            privateControl.noEffects();
            VerifyPlay protectedImage = new VerifyPlay(false);
            protectedImage.image.ime = true;
            protectedImage.onDetach = notify;
            protectedImage.check(1, "0!snapshot_policy");
            assert protectedImage.image.buffer.closed;
        }
        VerifyPlay deniedRead = new VerifyPlay(false);
        ActivityManager.permission = -1;
        deniedRead.check(1, "!input_permission");
        ActivityManager.permission = 0;
        deniedRead.noEffects();
        for (String check : List.of("observer_flags", "window_cache", "window_empty",
                "window_game", "window_bounds", "window_system", "controls_root", "controls_owner",
                "controls_policy")) {
            VerifyPlay refused = new VerifyPlay(false);
            switch (check) {
                case "observer_flags" -> UiAutomation.rejectFlags = true;
                case "window_cache" -> UiAutomation.cache = false;
                case "window_empty" -> UiAutomation.windows.clear();
                case "window_game" -> UiAutomation.windows.get(0).active = false;
                case "window_bounds" -> UiAutomation.windows.get(0).width--;
                case "window_system" -> UiAutomation.windows.get(0).type = AccessibilityWindowInfo.TYPE_SYSTEM;
                case "controls_root" -> UiAutomation.root = null;
                case "controls_owner" -> UiAutomation.root.pkg = "other.app";
                case "controls_policy" -> UiAutomation.root.password = true;
                default -> throw new AssertionError(check);
            }
            refused.check(1, "0!" + check);
            refused.noEffects();
        }
        VerifyPlay mismatch = new VerifyPlay(false);
        WindowInfosListener.foreground.ownerUid++;
        mismatch.check(3, "");
        mismatch.noEffects();
        VerifyPlay timedOut = new VerifyPlay(false);
        UiAutomation.timeout = true;
        try {
            timedOut.check(2, "");
            throw new AssertionError("Expected failed connection");
        } catch (java.util.concurrent.TimeoutException expected) {
            timedOut.noEffects();
        }
        for (int action : new int[]{2, 3}) {
            // Two different helper processes have distinct Binder objects.
            // Compare all geometry across the gap without a live listener.
            for (int cause = 0; cause < 9; cause++) {
                VerifyPlay stale = new VerifyPlay(false);
                InputWindowHandle handle = WindowInfosListener.foreground;
                handle.touchableRegion.rectangles = 2;
                stale.check(1, "0PNG");
                assert WindowInfosListener.current == null;
                switch (cause) {
                    case 0 -> handle.touchableRegion.inset++;
                    case 1 -> handle.transform.translation++;
                    case 2 -> WindowInfosListener.screen.mTransform.translation++;
                    case 3 -> handle.scaleFactor = 0.9f;
                    case 4 -> handle.surfaceInset++;
                    case 5 -> WindowInfosListener.screen.mLogicalSize.width--;
                    case 6 -> handle.frame.right--;
                    case 7 -> handle.touchableRegion.rectangles--;
                    case 8 -> handle.layoutParamsFlags++;
                }
                stale.check(action, "0");
                assert stale.events.isEmpty();
            }
            new VerifyPlay(false).check(1, "0PNG");
            VerifyPlay unchanged = new VerifyPlay(false);
            unchanged.onRelease = WindowInfosListener::report;
            unchanged.onDown = WindowInfosListener::report;
            unchanged.check(action, "0K");
            VerifyPlay changedWindow = new VerifyPlay(false);
            changedWindow.onDown = () -> {
                WindowInfosListener.foreground.frame.right--;
                WindowInfosListener.report();
            };
            changedWindow.check(action, "0");
            assert changedWindow.events.size() == 2 && changedWindow.events.get(1).action == 3;
            for (int cause = 0; cause < 5; cause++) {
                VerifyPlay shifted = new VerifyPlay(false);
                Runnable change = switch (cause) {
                    case 0 -> () -> WindowInfosListener.foreground.touchableRegion.inset++;
                    case 1 -> () -> WindowInfosListener.foreground.transform.translation++;
                    case 2 -> () -> WindowInfosListener.screen.mTransform.translation++;
                    case 3 -> () -> WindowInfosListener.foreground.scaleFactor = 0.9f;
                    default -> () -> WindowInfosListener.foreground.surfaceInset++;
                };
                shifted.onDown = () -> { change.run(); WindowInfosListener.report(); };
                shifted.check(action, "0");
                assert shifted.events.size() == 2 && shifted.events.get(1).action == 3;
            }
            VerifyPlay changedMenu = new VerifyPlay(false);
            changedMenu.onDown = () -> UiAutomation.root.text = "Exit";
            changedMenu.check(action, "0");
            assert changedMenu.events.get(changedMenu.events.size() - 1).action == MotionEvent.ACTION_CANCEL;
            for (MotionEvent event : changedMenu.events) assert event.action != MotionEvent.ACTION_UP;
            for (int cause = 0; cause < 6; cause++) {
                VerifyPlay stale = new VerifyPlay(false);
                AccessibilityNodeInfo root = UiAutomation.root;
                root.range = new AccessibilityNodeInfo.RangeInfo();
                root.actions.add(new AccessibilityNodeInfo.AccessibilityAction(16, "Play"));
                stale.check(1, "0PNG");
                assert !UiAutomation.connected;
                switch (cause) {
                    case 0 -> root.checked = 1;
                    case 1 -> root.actions.get(0).id++;
                    case 2 -> root.actions.get(0).label = "Exit";
                    case 3 -> root.actions.clear();
                    case 4 -> root.range.current++;
                    case 5 -> root.state = "Next";
                }
                stale.check(action, "0");
                assert stale.events.isEmpty();
            }
            // Return to the ordinary one-button frame for the remaining scenarios.
            new VerifyPlay(false).check(1, "0PNG");
            for (long frame : new long[]{0, -1, 100, 60000}) {
                VerifyPlay expired = new VerifyPlay(false);
                expired.frameMs = frame;
                expired.registrationDelay = 100;
                expired.check(action, "0");
                expired.noEffects();
            }
            for (int cause = 0; cause < 14; cause++) {
                VerifyPlay changed = new VerifyPlay(false);
                switch (cause) {
                    case 0 -> UiAutomation.windows.clear();
                    case 1 -> UiAutomation.windows.get(0).active = false;
                    case 2 -> UiAutomation.windows.get(0).width--;
                    case 3 -> UiAutomation.root.text = "Exit";
                    case 4 -> UiAutomation.root.enabled = false;
                    case 5 -> UiAutomation.root.password = true;
                    case 6 -> UiAutomation.root.sensitive = true;
                    case 7 -> UiAutomation.root.pkg = "other.app";
                    case 8 -> UiAutomation.root.id++;
                    case 9 -> UiAutomation.root.child = new AccessibilityNodeInfo();
                    case 10 -> UiAutomation.rejectFlags = true;
                    case 11 -> UiAutomation.cache = false;
                    case 12 -> UiAutomation.service = null;
                    case 13 -> UiAutomation.root = null;
                }
                changed.check(action, "0");
                changed.noEffects();
            }
            VerifyPlay notified = new VerifyPlay(false);
            notified.onDown = () -> UiAutomation.listener.onAccessibilityEvent(new AccessibilityEvent());
            notified.check(action, "0");
            assert notified.events.size() == 2 && notified.events.get(1).action == 3;
            VerifyPlay silent = new VerifyPlay(false);
            silent.onDown = () -> {
                // Simulate a covering overlay without delivering an async callback.
                AccessibilityWindowInfo extra = new AccessibilityWindowInfo();
                extra.type = AccessibilityWindowInfo.TYPE_SYSTEM;
                extra.active = false;
                extra.width = 1200;
                extra.height = 1200;
                UiAutomation.windows.add(extra);
            };
            silent.check(action, "0");
            assert silent.events.size() == 2 && silent.events.get(1).action == 3;
            VerifyPlay edge = new VerifyPlay(false);
            AccessibilityWindowInfo bar = new AccessibilityWindowInfo();
            bar.type = AccessibilityWindowInfo.TYPE_SYSTEM;
            bar.active = false;
            bar.width = 1200;
            bar.height = 120;
            UiAutomation.windows.add(bar);
            edge.check(action, "0");
            edge.noEffects();
            VerifyPlay denied = new VerifyPlay(false);
            ActivityManager.permission = -1;
            denied.check(action, "");
            ActivityManager.permission = 0;
            denied.noEffects();
            VerifyPlay covered = new VerifyPlay(false);
            covered.onRelease = WindowInfosListener::changed;
            covered.check(action, "0");
            covered.noEffects();
            VerifyPlay during = new VerifyPlay(false);
            during.onDown = WindowInfosListener::changed;
            during.check(action, "0");
            assert during.events.size() == 2 && during.events.get(1).action == 3;
            VerifyPlay late = new VerifyPlay(false);
            late.coverAt = 2;
            late.check(action, "0");
            assert late.events.get(late.events.size() - 1).action == MotionEvent.ACTION_CANCEL;
            for (MotionEvent event : late.events) assert event.action != MotionEvent.ACTION_UP;
        }
        for (int field = 0; field < 9; field++) {
            VerifyPlay hidden = new VerifyPlay(false);
            AccessibilityNodeInfo root = UiAutomation.root;
            root.item = new AccessibilityNodeInfo.CollectionItemInfo();
            switch (field) {
                case 0 -> root.pane = "Checkout";
                case 1 -> root.state = "Purchase";
                case 2 -> root.error = "Password";
                case 3 -> root.container = "Wallet";
                case 4 -> root.tooltip = "付款";
                case 5 -> root.description = "登入";
                case 6 -> root.item.column = "Verification";
                case 7 -> root.item.row = "Billing";
                case 8 -> root.actions.add(new AccessibilityNodeInfo.AccessibilityAction(16, "Sign in"));
            }
            for (int a : new int[]{1, 2, 3, 4}) hidden.check(a, a == 1 ? "0!controls_policy" : "0");
            hidden.noEffects();
        }
        for (String sensitive : new String[]{"password", "Browser", "Google Login", "Purchase",
                "Checkout", "Wallet", "PayPal", "android.widget.EditText", "example@invalid.test",
                "Sign in", "付款", "驗證碼", "授权", "x".repeat(2049)}) {
            VerifyPlay blocked = new VerifyPlay(false);
            UiAutomation.root.text = sensitive;
            for (int a : new int[]{1, 2, 3, 4}) blocked.check(a, a == 1 ? "0!controls_policy" : "0");
            blocked.noEffects();
            VerifyPlay lateSensitive = new VerifyPlay(false);
            lateSensitive.onScreen = () -> UiAutomation.root.text = sensitive;
            lateSensitive.check(1, "0!controls_policy");
            assert lateSensitive.image.buffer.closed;
        }
        VerifyPlay changedCapture = new VerifyPlay(false);
        changedCapture.onScreen = () -> UiAutomation.root.text = "Exit";
        changedCapture.check(1, "0!controls_changed");
        assert changedCapture.image.buffer.closed;
        VerifyPlay changedFocus = new VerifyPlay(false);
        // Keep focus through snapshot validation and the second controls
        // read, then lose it at the very last check before writing the PNG.
        changedFocus.onScreen = () -> changedFocus.checksUntilFocusLoss = 7;
        changedFocus.check(1, "0!window_changed");
        assert changedFocus.image.buffer.closed && UiAutomation.rootReads == 2;
        for (long hold : new long[]{-1, 0, 900000}) {
            VerifyPlay delayed = new VerifyPlay(false);
            delayed.holdMs = hold;
            delayed.check(4, "0");
            delayed.noEffects();
        }
    }
}
