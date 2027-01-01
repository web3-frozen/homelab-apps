// Stand-in Android services. Only synthetic packages and tasks.
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.*;
import android.os.IBinder;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import homelab.android.SeekerGame;
import java.io.ByteArrayOutputStream;
import java.io.PrintStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class VerifyGame implements IBinder, ITrustManager, IPackageManager, IWindowManager, IPowerManager {
    private final ActivityTaskManager.RootTaskInfo task = new ActivityTaskManager.RootTaskInfo();
    private final List<ResolveInfo> rows = new ArrayList<>();
    private final Map<String, PackageInfo> packages = new HashMap<>();
    private final InstallSourceInfo source = new InstallSourceInfo();
    private int queried, checked, installs;
    private boolean locked, safeMode, showing, interactive;
    private Runnable onLockRead = () -> {};
    private Runnable change = () -> {};

    public boolean isSafeModeEnabled() { return safeMode; }
    public boolean isKeyguardLocked() { return showing; }
    public boolean isDisplayInteractive(int id) { assert id == 0; return interactive; }
    public void userActivity(int id, long time, int event, int flags) {
        throw new AssertionError("Unexpected display input");
    }

    public boolean isDeviceLocked(int user, int device) {
        assert user == 0 && device == 0;
        assert !safeMode;
        boolean result = locked;
        onLockRead.run();
        return result;
    }

    public ParceledListSlice<ResolveInfo> queryIntentActivities(Intent intent, String type, long flags, int user) {
        assert Intent.ACTION_MAIN.equals(intent.action) && Intent.CATEGORY_LAUNCHER.equals(intent.category);
        assert type == null && flags == 0 && user == 0;
        queried++;
        return new ParceledListSlice<>(rows);
    }

    public PackageInfo getPackageInfo(String name, long flags, int user) {
        assert !name.startsWith("other.") && flags == 0 && user == 0;
        checked++;
        return packages.get(name);
    }

    public InstallSourceInfo getInstallSourceInfo(String name, int user) {
        assert !name.startsWith("other.") && user == 0;
        installs++;
        change.run();
        return source;
    }

    private PackageInfo add(String name, int category) {
        ApplicationInfo app = new ApplicationInfo();
        app.packageName = name;
        app.uid = 10500 + rows.size();
        app.category = category;
        app.flags = ApplicationInfo.FLAG_INSTALLED;
        app.enabled = true;
        ActivityInfo info = new ActivityInfo();
        info.applicationInfo = app;
        info.packageName = name;
        info.enabled = info.exported = true;
        ResolveInfo row = new ResolveInfo();
        row.activityInfo = info;
        rows.add(row);
        PackageInfo pkg = new PackageInfo();
        pkg.applicationInfo = app;
        pkg.packageName = name;
        pkg.firstInstallTime = System.currentTimeMillis() - 15000;
        packages.put(name, pkg);
        return pkg;
    }

    private void check(String expected, String... args) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        PrintStream original = System.out;
        try {
            System.setOut(new PrintStream(output));
            SeekerGame.main(args);
        } finally {
            System.setOut(original);
        }
        assert output.toString().equals(expected);
    }

    private void checkBootLookup(PackageInfo game) throws Exception {
        int initial = queried;
        long stamp = game.firstInstallTime;
        game.firstInstallTime = stamp - 7200000L;
        SystemClock.elapsed = 10800000L;
        // A sleeping display, swipe cover or non-visible task cannot authorize
        // a delayed lookup, even when Android reports no authentication needed.
        task.isVisible = true;
        showing = false;
        check("unavailable\n", "this-boot");
        interactive = showing = true;
        check("unavailable\n", "this-boot");
        showing = task.isVisible = false;
        check("unavailable\n", "this-boot");
        assert queried == initial;
        task.isVisible = true;
        check("none\n");
        check("candidate example.game\n", "this-boot");
        SystemClock.elapsed = 3600000L;
        check("none\n", "this-boot"); // install predates this boot
        SystemClock.elapsed = 86400000L;
        game.firstInstallTime = stamp - 43200000L;
        check("none\n", "this-boot"); // even a long boot has a fixed limit
        game.firstInstallTime = stamp + 3600000L;
        check("none\n", "this-boot");
        game.firstInstallTime = stamp - 7200000L;
        source.initiator = "other.store";
        check("none\n", "this-boot");
        source.initiator = source.installer;
        change = () -> showing = true;
        check("", "this-boot");
        showing = false;
        change = () -> interactive = false;
        check("", "this-boot");
        interactive = true;
        change = () -> task.isVisible = false;
        check("", "this-boot");
        task.isVisible = true;
        change = () -> locked = true;
        check("", "this-boot");
        locked = false;
        change = () -> task.taskId++;
        check("", "this-boot");
        change = () -> {};
        game.firstInstallTime = stamp;
    }

    private void run() throws Exception {
        for (String name : List.of("package", "trust", "window", "power")) ServiceManager.services.put(name, this);
        ActivityTaskManager.service = () -> task;
        task.topActivity = new ComponentName("com.yuurewards.app", "io.adjoe.sdk.internal.AdjoeActivity");
        task.userId = task.displayId = ActivityManager.user = 0;
        task.isRunning = true;
        task.mode = 1;
        task.taskId = 12;
        source.installer = source.initiator = "com.android.vending";
        source.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        check("", "not-an-option");
        check("", "this-boot", "extra");
        check("", "this-boot;other");
        locked = showing = true;
        ActivityTaskManager.service = () -> { throw new AssertionError("locked task query"); };
        safeMode = true;
        check("unavailable\n");
        safeMode = showing = false;
        check("unavailable\n");
        showing = true;
        check("device_locked\n");
        check("device_locked\n", "this-boot");
        onLockRead = () -> locked = false;
        check("unavailable\n");
        locked = true;
        onLockRead = () -> ActivityManager.user = 10;
        check("unavailable\n");
        onLockRead = () -> {};
        check("unavailable\n");
        assert queried == 0;
        ActivityTaskManager.service = () -> task;
        locked = false;
        ActivityManager.user = 10;
        check("unavailable\n");
        ActivityManager.user = 0;
        task.displayId = 1;
        check("unavailable\n");
        task.displayId = 0;
        ComponentName play = task.topActivity;
        task.topActivity = new ComponentName("com.yuurewards.app", ".Login");
        check("unavailable\n");
        task.topActivity = new ComponentName("other.private", play.getClassName());
        check("unavailable\n");
        check("unavailable\n", "this-boot");
        assert queried == 0;
        task.topActivity = play;
        add("other.private", -1);
        add("other.system", 0).applicationInfo.flags |= ApplicationInfo.FLAG_SYSTEM;
        add("other.disabled", 0).applicationInfo.enabled = false;
        add("other.profile", 0).applicationInfo.uid = 1010500;
        add("other.malformed\nname", 0);
        add("other.debug", 0).applicationInfo.flags |= ApplicationInfo.FLAG_DEBUGGABLE;
        check("none\n");
        assert checked == 0;
        PackageInfo game = add("example.game", 0);
        rows.add(rows.get(rows.size()-1));
        long validTime = game.firstInstallTime;
        game.firstInstallTime -= 3600000;
        check("none\n");
        game.firstInstallTime = validTime + 3600000;
        check("none\n");
        assert checked == 2 && installs == 0;
        game.firstInstallTime = validTime;
        source.installer = "other.store";
        check("none\n");
        source.installer = "com.android.vending";
        source.initiator = "other.initiator";
        check("none\n");
        source.initiator = source.installer;
        source.source = 3;
        check("none\n");
        source.source = PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED;
        check("candidate example.game\n");
        game.applicationInfo.category = -1;
        game.applicationInfo.flags |= ApplicationInfo.FLAG_IS_GAME;
        source.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        check("candidate example.game\n");
        checkBootLookup(game);
        change = () -> locked = true;
        check("");
        locked = false;
        change = () -> task.taskId++;
        check("");
        change = () -> SystemClock.elapsed += 8000;
        check("");
        change = () -> ActivityTaskManager.service = () -> { locked = true; return task; };
        check("");
        locked = false;
        ActivityTaskManager.service = () -> task;
        change = () -> {};
        add("android.test", 0);
        add("com.android.vending", 0);
        add("com.google.android.gms.game", 0);
        add("com.yuurewards.app", 0);
        check("candidate example.game\n");
        add("example.second", 0);
        check("ambiguous\n");
        check("ambiguous\n", "this-boot");
    }

    public static void main(String[] args) throws Exception { new VerifyGame().run(); }
}
