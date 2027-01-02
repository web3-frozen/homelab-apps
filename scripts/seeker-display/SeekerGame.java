// Android 16. A single recent Play-installed game, only while yuu Play is unlocked.
// The launcher query and all package comparisons stay on the phone.
// The fixed installed modes list eligible launcher games only under the same guard.
package homelab.android;

import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.IActivityTaskManager;
import android.app.TaskInfo;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.IPackageManager;
import android.content.pm.InstallSourceInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.ParceledListSlice;
import android.content.pm.ResolveInfo;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import java.io.DataInputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.TreeMap;

public final class SeekerGame {
    private static final String STORE = "com.android.vending";
    private static final String COUNT = "--count";
    private static final String INSTALLED = "--installed";
    private static final String INSTALLED_HOME = "--installed-home";
    private static final String START = "--start";
    private static final String START_HOME = "--start-home";
    private static final int MAX_GAMES = 32;
    private static final int MAX_LAUNCHERS = 1024;
    private static final int EXCLUDED = ApplicationInfo.FLAG_SYSTEM
            | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP | ApplicationInfo.FLAG_DEBUGGABLE
            | ApplicationInfo.FLAG_TEST_ONLY | ApplicationInfo.FLAG_SUSPENDED;

    private SeekerGame() {}

    private static int playTask(ITrustManager trust) throws Exception {
        // A trusted device can have a swipe cover. Only inspect install metadata
        // when Android says the physical user's apps require no authentication.
        // Never dismiss the cover, read pixels or query a UI hierarchy.
        if (ActivityManager.getCurrentUser() != 0 || trust.isDeviceLocked(0, 0)) return -1;
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || top.userId != 0 || top.displayId != 0
                || top.getWindowingMode() != 1 || top.topActivity == null
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())
                || !"io.adjoe.sdk.internal.AdjoeActivity".equals(top.topActivity.getClassName())) {
            return -1;
        }
        if (ActivityManager.getCurrentUser() != 0 || trust.isDeviceLocked(0, 0)) return -1;
        return top.taskId;
    }

    private static boolean game(ApplicationInfo app) {
        return app != null && app.enabled && app.uid >= 10000 && app.uid <= 19999
                && (app.flags & (EXCLUDED | ApplicationInfo.FLAG_INSTALLED)) == ApplicationInfo.FLAG_INSTALLED
                && (app.category == ApplicationInfo.CATEGORY_GAME
                    || (app.flags & ApplicationInfo.FLAG_IS_GAME) != 0);
    }

    private static String identify(IPackageManager pm, long now) throws Exception {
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
                    || pkg.firstInstallTime < now - 3600000L || pkg.firstInstallTime > now) continue;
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

    private static long installedTask(ITrustManager trust, IWindowManager windows, String mode)
            throws Exception {
        IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
        if (ActivityManager.getCurrentUser() != 0 || windows.isKeyguardLocked()
                || trust.isDeviceLocked(0, 0) || !power.isDisplayInteractive(0)) return -1;
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || !top.isVisible || !top.isFocused
                || !top.isVisibleRequested || top.taskId <= 0 || top.baseActivity == null
                || !"com.yuurewards.app".equals(top.baseActivity.getPackageName())
                || top.userId != 0 || top.displayId != 0 || top.getWindowingMode() != 1
                || top.isActivityStackTransparent
                || top.topActivity == null
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())
                || !"io.adjoe.sdk.internal.AdjoeActivity".equals(top.topActivity.getClassName())) {
            return -1;
        }
        // A public selection requires the controller to verify both window
        // records. The separate count reads no UI and cannot grant a start.
        // Even a count requires a known base under a translucent activity.
        if (INSTALLED_HOME.equals(mode) || START_HOME.equals(mode)
                || (COUNT.equals(mode) && top.isTopActivityTransparent)) {
            if (top.numActivities != 2
                    || !"com.dfg.anfield.activity.MainActivity".equals(top.baseActivity.getClassName())) return -1;
        } else if (top.isTopActivityTransparent) return -1;
        if (ActivityManager.getCurrentUser() != 0 || windows.isKeyguardLocked()
                || trust.isDeviceLocked(0, 0) || !power.isDisplayInteractive(0)) return -1;
        return ((long) top.taskId << 1) | (top.isTopActivityTransparent ? 1 : 0);
    }

    private static boolean validPackageName(String name) {
        if (name == null || name.length() > 160) return false;
        if (name.equals("com.yuurewards.app") || name.startsWith("com.yuurewards.app.")
                || name.startsWith("android.") || name.equals("com.android")
                || name.startsWith("com.android.") || name.equals("com.google.android")
                || name.startsWith("com.google.android.")) {
            return false;
        }
        return name.matches("[a-zA-Z][a-zA-Z0-9_]*(\\.[a-zA-Z][a-zA-Z0-9_]*)+");
    }

    private static boolean validLauncherName(String name) {
        return name != null && name.length() <= 255
                && name.matches("[a-zA-Z_][a-zA-Z0-9_]*(\\.[a-zA-Z_][a-zA-Z0-9_]*)+");
    }

    private static String installedGames(IPackageManager pm, long now) throws Exception {
        Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        ParceledListSlice<ResolveInfo> slice = pm.queryIntentActivities(launcher, null, 0L, 0);
        if (slice == null) return null;
        List<ResolveInfo> resolved = slice.getList();
        if (resolved == null || resolved.size() > MAX_LAUNCHERS) return null;
        TreeMap<String, String> games = new TreeMap<>();
        HashMap<String, Integer> uids = new HashMap<>();
        HashMap<String, Long> installTimes = new HashMap<>();
        HashSet<String> rejected = new HashSet<>();
        for (ResolveInfo row : resolved) {
            if (row == null || row.activityInfo == null) continue;
            ActivityInfo info = row.activityInfo;
            ApplicationInfo app = info.applicationInfo;
            if (!info.exported || !info.enabled || !game(app)) continue;
            String name = info.packageName;
            if (!validPackageName(name) || !name.equals(app.packageName)) continue;
            if (rejected.contains(name)) continue;
            // An unsupported second component (e.g. an inner class) also
            // makes the package ambiguous, independent of resolution order.
            if (!validLauncherName(info.name)) {
                games.remove(name);
                rejected.add(name);
                continue;
            }
            int uid;
            long installed;
            Integer cachedUid = uids.get(name);
            if (cachedUid == null) {
                PackageInfo pkg = pm.getPackageInfo(name, 0L, 0);
                if (pkg == null || !name.equals(pkg.packageName) || !game(pkg.applicationInfo)
                        || !name.equals(pkg.applicationInfo.packageName)) {
                    rejected.add(name);
                    continue;
                }
                uid = pkg.applicationInfo.uid;
                installed = pkg.firstInstallTime;
                if (installed <= 0L || installed > now) {
                    rejected.add(name);
                    continue;
                }
                String[] owners = pm.getPackagesForUid(uid);
                if (owners == null || owners.length != 1 || !name.equals(owners[0])) {
                    rejected.add(name);
                    continue;
                }
                InstallSourceInfo source = pm.getInstallSourceInfo(name, 0);
                if (source == null || !STORE.equals(source.getInstallingPackageName())
                        || !STORE.equals(source.getInitiatingPackageName())
                        || (source.getPackageSource() != PackageInstaller.PACKAGE_SOURCE_STORE
                            && source.getPackageSource() != PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED)) {
                    rejected.add(name);
                    continue;
                }
                uids.put(name, Integer.valueOf(uid));
                installTimes.put(name, Long.valueOf(installed));
            } else {
                uid = cachedUid.intValue();
                installed = installTimes.get(name).longValue();
            }
            if (uid != app.uid) {
                games.remove(name);
                rejected.add(name);
                continue;
            }
            String line = name + ' ' + uid + ' ' + installed + ' ' + info.name + '\n';
            String prior = games.get(name);
            if (prior == null) {
                games.put(name, line);
            } else if (!prior.equals(line)) {
                // Multiple distinct launchers disqualify just this package.
                // Later duplicates must never put it back in the result.
                games.remove(name);
                rejected.add(name);
            }
        }
        if (games.size() > MAX_GAMES) return null;
        StringBuilder output = new StringBuilder();
        output.append("games ").append(games.size()).append('\n');
        for (String line : games.values()) output.append(line);
        return output.toString();
    }

    private static void installed(ITrustManager trust, IWindowManager windows, String mode) throws Exception {
        boolean launch = START.equals(mode) || START_HOME.equals(mode);
        DataInputStream in = new DataInputStream(System.in);
        int expectedTask = in.readInt();
        long task = installedTask(trust, windows, mode);
        if (expectedTask <= 0 || task < 0 || (task >> 1) != expectedTask) {
            System.out.println("unavailable");
            return;
        }
        long start = SystemClock.elapsedRealtime();
        IPackageManager pm = IPackageManager.Stub.asInterface(ServiceManager.getService("package"));
        String result = installedGames(pm, System.currentTimeMillis());
        if (result == null) return;
        Intent target = null;
        IActivityTaskManager tasks = ActivityTaskManager.getService();
        if (launch) {
            // No package, component or intent crosses the input boundary.
            // Select by index only inside this freshly reverified game list.
            int index = in.readUnsignedByte();
            byte[] expected = new byte[32];
            in.readFully(expected);
            byte[] actual = MessageDigest.getInstance("SHA-256").digest(result.getBytes(StandardCharsets.US_ASCII));
            if (!MessageDigest.isEqual(expected, actual)) return;
            String[] lines = result.split("\n");
            if (index >= lines.length - 1) return;
            String[] row = lines[index + 1].split(" ");
            if (row.length != 4 || !validPackageName(row[0]) || !validLauncherName(row[3])) return;
            target = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                    .setPackage(row[0]).setComponent(new ComponentName(row[0], row[3]))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        if (installedTask(trust, windows, mode) != task) return;
        long elapsed = SystemClock.elapsedRealtime() - start;
        if (elapsed < 0 || elapsed >= 8000) return;
        if (COUNT.equals(mode)) {
            // Reveal no list or launcher metadata. Only a singleton can
            // identify the already-played game without a package probe.
            String[] lines = result.split("\n");
            int count = lines.length - 1;
            if (count < 0 || count > MAX_GAMES || !lines[0].equals("games " + count)) return;
            String suffix = count == 1 ? " " + lines[1].split(" ")[0] : "";
            System.out.println("count " + count + suffix);
            return;
        }
        if (!launch) {
            System.out.print(result);
            return;
        }
        // The controller re-reads both the visible windows and public
        // Playtime controls after this marker, before releasing the start.
        // Charge the entire round trip against its remaining monotonic
        // budget. Host and handset wall clocks need not agree.
        long ready = SystemClock.elapsedRealtime();
        System.out.write('V');
        System.out.flush();
        if (in.read() != 1) return;
        int remaining = in.readInt();
        if (remaining <= 0 || remaining > 60000 || installedTask(trust, windows, mode) != task) return;
        long waited = SystemClock.elapsedRealtime() - ready;
        if (waited < 0 || waited >= remaining || waited >= 15000) return;
        int status = tasks.startActivityAsUser(null, "com.android.shell", null, target, null,
                null, null, -1, 0, null, null, 0);
        if (status == ActivityManager.START_SUCCESS || status == ActivityManager.START_TASK_TO_FRONT
                || status == ActivityManager.START_DELIVERED_TO_TOP) System.out.write('S');
    }

    public static void main(String[] args) throws Exception {
        boolean installed = args.length == 1 && (COUNT.equals(args[0]) || INSTALLED.equals(args[0])
                || INSTALLED_HOME.equals(args[0]) || START.equals(args[0]) || START_HOME.equals(args[0]));
        if (args.length != 0 && !installed) return;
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
        if (installed) {
            installed(trust, windows, args[0]);
            System.out.flush();
            return;
        }
        int task = playTask(trust);
        if (task < 0) {
            System.out.println("unavailable");
            return;
        }
        long start = SystemClock.elapsedRealtime();
        IPackageManager pm = IPackageManager.Stub.asInterface(ServiceManager.getService("package"));
        String result = identify(pm, System.currentTimeMillis());
        if (playTask(trust) == task && SystemClock.elapsedRealtime() - start < 8000) {
            System.out.println(result);
        }
    }
}
