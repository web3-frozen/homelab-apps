// One operation over the existing authenticated USB transport. Never capture
// the display, use a cached image, or inject a gesture with an unspecified UID.
package homelab.android;

import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.IActivityTaskManager;
import android.app.TaskInfo;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.content.pm.ApplicationInfo;
import android.content.pm.IPackageManager;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.graphics.Bitmap;
import android.graphics.Point;
import android.hardware.HardwareBuffer;
import android.hardware.input.IInputManager;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import android.view.InputWindowHandle;
import android.view.MotionEvent;
import android.window.TaskSnapshot;
import android.window.WindowInfosListener;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;

public final class SeekerPlay extends WindowInfosListener {
    private static final int CHECK = 0, SCREEN = 1, TAP = 2, SWIPE = 3, ACTIVITY = 4;
    private static final String STORE = "com.android.vending";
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

    @Override
    public void onWindowInfosChanged(InputWindowHandle[] handles, DisplayInfo[] displays) {
        // A non-focusable overlay need not change the task or the input target.
        // Latch every change, even if the overlay subsequently disappears. We
        // never need to inspect or export the contents of another window.
        windowsChanged = true;
    }

    private SeekerPlay(DataInputStream in) throws Exception {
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
        return (action == CHECK || action == SCREEN || action == ACTIVITY)
                && x == 0 && y == 0 && endX == 0 && endY == 0 && duration == 0;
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
        return top != null && top.isRunning && top.isVisible && top.userId == 0
                && top.displayId == 0 && top.taskId == task && top.getWindowingMode() == 1
                && matches(top.topActivity) && top.baseActivity != null
                && app.equals(top.baseActivity.getPackageName()) && ready();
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
        InstallSourceInfo source = pm.getInstallSourceInfo(app, 0);
        return source != null && STORE.equals(source.getInstallingPackageName())
                && STORE.equals(source.getInitiatingPackageName())
                && (source.getPackageSource() == PackageInstaller.PACKAGE_SOURCE_STORE
                    || source.getPackageSource() == PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED);
    }

    private void screen() throws Exception {
        // Fresh, task-only capture. Do not update the recents cache or touch disk.
        TaskSnapshot image = tasks.takeTaskSnapshot(task, false);
        if (image == null) return;
        ByteArrayOutputStream png = new ByteArrayOutputStream();
        try (HardwareBuffer buffer = image.getHardwareBuffer()) {
            Point size = image.getTaskSize();
            if (buffer == null || !image.isRealSnapshot() || image.hasImeSurface()
                    || image.isTranslucent() || !matches(image.getTopActivityComponent())
                    || image.getRotation() != rotation || size == null || size.x != width
                    || size.y != height || !focused()) return;
            Bitmap hardware = Bitmap.wrapHardwareBuffer(buffer, image.getColorSpace());
            if (hardware == null) return;
            Bitmap copy = hardware.copy(Bitmap.Config.ARGB_8888, false);
            if (copy == null) return;
            Bitmap preview = Bitmap.createScaledBitmap(copy, width / 2, height / 2, true);
            if (!preview.compress(Bitmap.CompressFormat.PNG, 100, png) || png.size() > 3500000) return;
        }
        if (focused()) png.writeTo(System.out);
    }

    private boolean motion(IInputManager input, long down, int kind, float px, float py) throws Exception {
        float pressure = kind == MotionEvent.ACTION_UP || kind == MotionEvent.ACTION_CANCEL ? 0f : 1f;
        MotionEvent event = MotionEvent.obtain(down, SystemClock.uptimeMillis(), kind, px, py,
                pressure, 1f, 0, 1f, 1f, 0, 0, 0x1002 /* touchscreen */, 0 /* display */);
        try {
            if (kind != MotionEvent.ACTION_CANCEL && windowsChanged) return false;
            // Android rejects a different input target even if focus races the last check.
            return input.injectInputEventToTarget(event, 2 /* WAIT_FOR_FINISHED */, uid);
        } finally {
            event.recycle();
        }
    }

    private boolean gesture() throws Exception {
        IInputManager input = IInputManager.Stub.asInterface(ServiceManager.getService("input"));
        windows.syncInputTransactions(false);
        if (!focused() || windowsChanged) return false;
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
            if (!focused() || windowsChanged || SystemClock.uptimeMillis() - down > duration + 500) {
                return false;
            }
            completed = motion(input, down, MotionEvent.ACTION_UP, endX, endY);
            return completed;
        } finally {
            // Never send an UP to complete a gesture that lost its target.
            if (!completed) motion(input, down, MotionEvent.ACTION_CANCEL, x, y);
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
        boolean touch = action == TAP || action == SWIPE;
        if (touch) {
            if (ActivityManager.checkUidPermission("android.permission.ACCESS_SURFACE_FLINGER",
                    2000 /* shell */) != 0) return;
            // Subscribe before the controller's last visibility check. A new
            // app_process may have no cached initial window data.
            register();
        }
        try {
            release(in);
        } finally {
            if (touch) unregister();
        }
    }

    private void release(DataInputStream in) throws Exception {
        // Only the controller can release the action after rechecking the native
        // window and (for pixels, gestures and display signals) the public UI.
        System.out.write('0' + rotation);
        System.out.flush();
        if (in.read() != 1 || !focused() || !installedGame() || !focused()) return;
        if (action == SCREEN) {
            screen();
            return;
        }
        if (action == ACTIVITY) {
            long until = in.readLong();
            long now = System.currentTimeMillis();
            if (until <= now || until > now + 600000) return;
            power.userActivity(0, SystemClock.uptimeMillis(), 0, 0);
        }
        if ((action == TAP || action == SWIPE) && !gesture()) return;
        System.out.write('K');
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 0) return;
        DataInputStream in = new DataInputStream(System.in);
        new SeekerPlay(in).run(in);
        System.out.flush();
    }
}
