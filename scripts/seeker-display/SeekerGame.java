// Android 16. A single recent Play-installed game, only while yuu Play is unlocked.
// The launcher query and all package comparisons stay on the phone.
package homelab.android;

import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.TaskInfo;
import android.app.trust.ITrustManager;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.IPackageManager;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.ResolveInfo;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import java.util.HashSet;

public final class SeekerGame {
    private static final String STORE = "com.android.vending";
    private static final long HOUR = 3600000L;
    private static final int EXCLUDED = ApplicationInfo.FLAG_SYSTEM
            | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP | ApplicationInfo.FLAG_DEBUGGABLE
            | ApplicationInfo.FLAG_TEST_ONLY | ApplicationInfo.FLAG_SUSPENDED;

    private SeekerGame() {}

    private static boolean ready(ITrustManager trust, IWindowManager windows, boolean thisBoot)
            throws Exception {
        if (thisBoot) {
            IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
            if (!power.isDisplayInteractive(0) || windows.isKeyguardLocked()) return false;
        }
        return ActivityManager.getCurrentUser() == 0 && !trust.isDeviceLocked(0, 0);
    }

    private static int playTask(ITrustManager trust, IWindowManager windows, boolean thisBoot)
            throws Exception {
        // A trusted device can have a swipe cover. Only inspect install metadata
        // when Android says the physical user's apps require no authentication.
        // Never dismiss the cover, read pixels or query a UI hierarchy.
        if (!ready(trust, windows, thisBoot)) return -1;
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || top.userId != 0 || top.displayId != 0
                || (thisBoot && !top.isVisible)
                || top.getWindowingMode() != 1 || top.topActivity == null
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())
                || !"io.adjoe.sdk.internal.AdjoeActivity".equals(top.topActivity.getClassName())) {
            return -1;
        }
        if (!ready(trust, windows, thisBoot)) return -1;
        return top.taskId;
    }

    private static boolean game(ApplicationInfo app) {
        return app != null && app.enabled && app.uid >= 10000 && app.uid <= 19999
                && (app.flags & (EXCLUDED | ApplicationInfo.FLAG_INSTALLED)) == ApplicationInfo.FLAG_INSTALLED
                && (app.category == ApplicationInfo.CATEGORY_GAME
                    || (app.flags & ApplicationInfo.FLAG_IS_GAME) != 0);
    }

    private static String identify(IPackageManager pm, long now, long maxAge) throws Exception {
        Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        HashSet<String> seen = new HashSet<>();
        String match = null;
        for (ResolveInfo resolved : pm.queryIntentActivities(launcher, null, 0L, 0).getList()) {
            ActivityInfo info = resolved.activityInfo;
            if (info == null || !info.exported || !info.enabled || !game(info.applicationInfo)) continue;
            String name = info.packageName;
            if (name == null || !name.equals(info.applicationInfo.packageName)
                    || name.equals("com.yuurewards.app") || name.startsWith("android.")
                    || name.startsWith("com.android.") || name.equals("com.google.android.gms")
                    || name.startsWith("com.google.android.gms.")
                    || name.length() > 160 || !name.matches("[a-zA-Z][a-zA-Z0-9_]*(\\.[a-zA-Z][a-zA-Z0-9_]*)+")
                    || !seen.add(name)) continue;
            PackageInfo pkg = pm.getPackageInfo(name, 0L, 0);
            if (pkg == null || !name.equals(pkg.packageName) || !game(pkg.applicationInfo)
                    || !name.equals(pkg.applicationInfo.packageName)
                    || pkg.applicationInfo.uid != info.applicationInfo.uid
                    || pkg.firstInstallTime <= 0 || pkg.firstInstallTime < now - maxAge
                    || pkg.firstInstallTime > now) continue;
            InstallSourceInfo source = pm.getInstallSourceInfo(name, 0);
            if (source == null || !STORE.equals(source.getInstallingPackageName())
                    || !STORE.equals(source.getInitiatingPackageName())
                    || (source.getPackageSource() != PackageInstaller.PACKAGE_SOURCE_STORE
                    && source.getPackageSource() != PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED)) continue;
            if (match != null) return "ambiguous";
            match = name;
        }
        return match == null ? "none" : "candidate " + match;
    }

    public static void main(String[] args) throws Exception {
        boolean thisBoot = args.length == 1 && "this-boot".equals(args[0]);
        if (args.length != 0 && !thisBoot) return;
        // Android skips normal trust initialization when booting in safe mode.
        IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
        if (ActivityManager.getCurrentUser() != 0 || windows.isSafeModeEnabled()) {
            System.out.println("unavailable");
            return;
        }
        // Distinguish required authentication from a swipe cover or a missing
        // Playtime task. Do not query tasks or packages on this path.
        ITrustManager trust = ITrustManager.Stub.asInterface(ServiceManager.getService("trust"));
        if (trust.isDeviceLocked(0, 0)) {
            boolean confirmed = ActivityManager.getCurrentUser() == 0 && windows.isKeyguardLocked()
                    && trust.isDeviceLocked(0, 0) && ActivityManager.getCurrentUser() == 0;
            System.out.println(confirmed ? "device_locked" : "unavailable");
            return;
        }
        int task = playTask(trust, windows, thisBoot);
        if (task < 0) {
            System.out.println("unavailable");
            return;
        }
        long start = SystemClock.elapsedRealtime();
        long now = System.currentTimeMillis();
        long maxAge = thisBoot ? Math.min(start, 12 * HOUR) : HOUR;
        if (maxAge <= 0 || now <= maxAge) return;
        IPackageManager pm = IPackageManager.Stub.asInterface(ServiceManager.getService("package"));
        String result = identify(pm, now, maxAge);
        if (playTask(trust, windows, thisBoot) != task) return;
        long elapsed = SystemClock.elapsedRealtime() - start;
        long wall = System.currentTimeMillis() - now;
        if (elapsed >= 0 && elapsed < 8000 && wall >= 0 && wall < 8000
                && Math.abs(elapsed - wall) < 1000) {
            System.out.println(result);
        }
    }
}
