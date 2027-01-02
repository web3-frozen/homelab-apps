// Stand-in Android services. Only synthetic packages and tasks.
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.IActivityTaskManager;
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
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.io.PrintStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class VerifyGame implements IBinder, ITrustManager, IPackageManager, IWindowManager, IPowerManager, IActivityTaskManager {
    private static final long OLD = 1_600_000_000_000L;
    private final ActivityTaskManager.RootTaskInfo task = new ActivityTaskManager.RootTaskInfo();
    private final List<ResolveInfo> rows = new ArrayList<>();
    private final Map<String, PackageInfo> packages = new HashMap<>();
    private final Map<String, InstallSourceInfo> sourceOverrides = new HashMap<>();
    private final Map<Integer, String[]> uidOverrides = new HashMap<>();
    private final InstallSourceInfo source = new InstallSourceInfo();
    private int queried, checked, installs, taskQueries;
    private boolean locked, safeMode, showing, asleep;
    private int launches, launchResult;
    private byte[] request;
    private Runnable onRelease = () -> {};

    public ActivityTaskManager.RootTaskInfo getFocusedRootTaskInfo() {
        taskQueries++;
        return task;
    }

    public int startActivityAsUser(android.app.IApplicationThread caller, String callingPackage,
            String feature, Intent intent, String type, IBinder resultTo, String resultWho,
            int code, int flags, android.app.ProfilerInfo profiler, android.os.Bundle options, int user) {
        assert !showing && !locked && !asleep && task.taskId == 77 && taskQueries == 3;
        assert caller == null && "com.android.shell".equals(callingPackage) && feature == null;
        assert type == null && resultTo == null && resultWho == null && code == -1;
        assert flags == 0 && profiler == null && options == null && user == 0;
        assert Intent.ACTION_MAIN.equals(intent.action) && Intent.CATEGORY_LAUNCHER.equals(intent.category);
        assert intent.flags == Intent.FLAG_ACTIVITY_NEW_TASK && "com.z.game".equals(intent.target);
        assert intent.target.equals(intent.component.getPackageName());
        assert "com.z.game.Main".equals(intent.component.getClassName());
        launches++;
        return launchResult;
    }

    public boolean isDisplayInteractive(int display) {
        assert display == 0;
        return !asleep;
    }
    public void userActivity(int display, long time, int event, int flags) {
        throw new AssertionError("Unexpected activity signal");
    }
    private Runnable onLockRead = () -> {};
    private Runnable change = () -> {};

    public boolean isSafeModeEnabled() { return safeMode; }
    public boolean isKeyguardLocked() { return showing; }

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

    public String[] getPackagesForUid(int uid) {
        if (uidOverrides.containsKey(uid)) return uidOverrides.get(uid);
        List<String> names = new ArrayList<>();
        for (PackageInfo pkg : packages.values()) {
            if (pkg != null && pkg.applicationInfo != null && pkg.applicationInfo.uid == uid) {
                names.add(pkg.packageName);
            }
        }
        return names.toArray(new String[0]);
    }

    public InstallSourceInfo getInstallSourceInfo(String name, int user) {
        assert !name.startsWith("other.") && user == 0;
        installs++;
        change.run();
        InstallSourceInfo override = sourceOverrides.get(name);
        return override == null ? source : override;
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

    private ApplicationInfo newApp(String name, int uid) {
        ApplicationInfo app = new ApplicationInfo();
        app.packageName = name;
        app.uid = uid;
        app.category = ApplicationInfo.CATEGORY_GAME;
        app.flags = ApplicationInfo.FLAG_INSTALLED;
        app.enabled = true;
        return app;
    }

    private ResolveInfo addRow(String name, String cls, int uid) {
        ActivityInfo info = new ActivityInfo();
        info.applicationInfo = newApp(name, uid);
        info.packageName = name;
        info.name = cls;
        info.enabled = info.exported = true;
        ResolveInfo row = new ResolveInfo();
        row.activityInfo = info;
        rows.add(row);
        return row;
    }

    private PackageInfo addPackageInfo(String name, int uid, long time) {
        PackageInfo pkg = new PackageInfo();
        pkg.applicationInfo = newApp(name, uid);
        pkg.packageName = name;
        pkg.firstInstallTime = time;
        packages.put(name, pkg);
        return pkg;
    }

    private ResolveInfo addInstalled(String name, String cls, int uid, long time) {
        ResolveInfo row = addRow(name, cls, uid);
        addPackageInfo(name, uid, time);
        return row;
    }

    private void check(String expected, String... args) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        PrintStream original = System.out;
        InputStream input = System.in;
        try {
            System.setOut(new PrintStream(output));
            System.setIn(new ByteArrayInputStream(request == null ? ByteBuffer.allocate(4).putInt(77).array() : request) {
                public synchronized int read() {
                    if (available() == 5 && output.toString().equals("V")) onRelease.run();
                    return super.read();
                }
            });
            SeekerGame.main(args);
        } finally {
            System.setOut(original);
            System.setIn(input);
        }
        assert output.toString().equals(expected);
    }

    private void resetInstalled() {
        launches = launchResult = 0;
        request = null;
        onRelease = () -> {};
        rows.clear();
        packages.clear();
        sourceOverrides.clear();
        uidOverrides.clear();
        queried = checked = installs = taskQueries = 0;
        locked = safeMode = showing = asleep = false;
        onLockRead = () -> {};
        change = () -> {};
        source.installer = source.initiator = "com.android.vending";
        source.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        task.topActivity = new ComponentName("com.yuurewards.app", "io.adjoe.sdk.internal.AdjoeActivity");
        task.baseActivity = task.topActivity;
        task.userId = task.displayId = ActivityManager.user = 0;
        task.isRunning = task.isVisible = task.isFocused = task.isVisibleRequested = true;
        task.isTopActivityTransparent = task.isActivityStackTransparent = false;
        task.mode = 1;
        task.taskId = 77;
        task.numActivities = 1;
        SystemClock.elapsed = 500;
        ActivityTaskManager.service = this;
    }

    private void taskReject(Runnable mutate) throws Exception {
        resetInstalled();
        addInstalled("com.example.ok", "com.example.ok.Main", 10500, OLD);
        mutate.run();
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0;
    }

    private void switchReject(Runnable mutate) throws Exception {
        resetInstalled();
        addInstalled("com.example.game", "com.example.game.Main", 10800, OLD);
        change = mutate;
        check("", "--installed");
        assert queried == 1 && checked == 1 && installs == 1;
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
        locked = showing = true;
        ActivityTaskManager.service = () -> { throw new AssertionError("locked task query"); };
        safeMode = true;
        check("unavailable\n");
        safeMode = showing = false;
        check("unavailable\n");
        showing = true;
        check("device_locked\n");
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
        runInstalled();
    }

    private void runInstalled() throws Exception {
        resetInstalled();
        check("", "--installed", "extra");
        check("", "");
        check("", "--Installed");
        check("", "--installed=1");
        assert queried == 0 && checked == 0 && installs == 0;

        resetInstalled();
        safeMode = true;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        ActivityManager.user = 10;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        locked = showing = true;
        check("device_locked\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        locked = true;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        showing = true;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        onLockRead = () -> locked = true;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        resetInstalled();
        onLockRead = () -> ActivityManager.user = 10;
        check("unavailable\n", "--installed");
        assert queried == 0 && checked == 0 && installs == 0 && taskQueries == 0;

        taskReject(() -> task.isRunning = false);
        taskReject(() -> task.isVisible = false);
        taskReject(() -> task.isFocused = false);
        taskReject(() -> asleep = true);
        taskReject(() -> task.isVisibleRequested = false);
        taskReject(() -> task.baseActivity = new ComponentName("other.app", "other.Main"));
        taskReject(() -> task.isTopActivityTransparent = true);
        taskReject(() -> task.isActivityStackTransparent = true);
        taskReject(() -> task.displayId = 1);
        taskReject(() -> task.userId = 10);
        taskReject(() -> task.mode = 6);
        taskReject(() -> task.topActivity = new ComponentName("com.yuurewards.app", ".Login"));
        taskReject(() -> task.topActivity = new ComponentName("other.private", "io.adjoe.sdk.internal.AdjoeActivity"));
        taskReject(() -> ActivityTaskManager.service = () -> null);

        resetInstalled();
        check("", "--count", "com.other.app");
        check("", "--count=1");
        assert queried == 0;
        check("count 0\n", "--count");
        addInstalled("com.any.good", "com.any.good.Main", 10702, OLD);
        check("count 1 com.any.good\n", "--count");
        addInstalled("com.any.other", "com.any.other.Main", 10703, OLD);
        check("count 2\n", "--count");
        task.isTopActivityTransparent = true;
        check("unavailable\n", "--count");
        task.numActivities = 2;
        task.baseActivity = new ComponentName("com.yuurewards.app", "com.dfg.anfield.activity.MainActivity");
        check("count 2\n", "--count");
        assert launches == 0;
        for (int i = 0; i < 7; i++) {
            resetInstalled();
            addInstalled("com.any.good", "com.any.good.Main", 10702, OLD);
            switch (i) {
                case 0 -> showing = true;
                case 1 -> asleep = true;
                case 2 -> task.taskId = 78;
                case 3 -> task.topActivity = new ComponentName("other.app", "io.adjoe.sdk.internal.AdjoeActivity");
                case 4 -> change = () -> task.taskId++;
                case 5 -> change = () -> locked = true;
                case 6 -> change = () -> SystemClock.elapsed += 8000;
            }
            check(i < 4 ? "unavailable\n" : "", "--count");
            assert queried == (i < 4 ? 0 : 1) && launches == 0;
        }

        resetInstalled();
        check("unavailable\n", "--installed-home");
        task.numActivities = 2;
        task.isTopActivityTransparent = true;
        check("unavailable\n", "--installed-home");
        task.baseActivity = new ComponentName("com.yuurewards.app", "com.dfg.anfield.activity.MainActivity");
        task.numActivities = 3;
        check("unavailable\n", "--installed-home");
        task.numActivities = 2;
        task.isActivityStackTransparent = true;
        check("unavailable\n", "--installed-home");
        task.isActivityStackTransparent = false;
        check("unavailable\n", "--installed");
        assert queried == 0;
        addInstalled("com.any.good", "com.any.good.Main", 10702, OLD);
        check("games 1\ncom.any.good 10702 " + OLD + " com.any.good.Main\n", "--installed-home");
        change = () -> task.isTopActivityTransparent = false;
        check("", "--installed-home");

        resetInstalled();
        addInstalled("com.zeta.game", "com.zeta.game.Entry", 10501, OLD + 2);
        ResolveInfo legacyRow = addInstalled("com.legacy.game", "com.legacy.game.Legacy", 10503, OLD + 3);
        PackageInfo legacyPkg = packages.get("com.legacy.game");
        legacyRow.activityInfo.applicationInfo.category = -1;
        legacyRow.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_IS_GAME;
        legacyPkg.applicationInfo.category = -1;
        legacyPkg.applicationInfo.flags |= ApplicationInfo.FLAG_IS_GAME;
        InstallSourceInfo legacySource = new InstallSourceInfo();
        legacySource.installer = legacySource.initiator = "com.android.vending";
        legacySource.source = PackageInstaller.PACKAGE_SOURCE_UNSPECIFIED;
        sourceOverrides.put("com.legacy.game", legacySource);
        addInstalled("com.alpha.game", "org.vendor.ns.MainActivity", 10502, OLD + 1);
        check("games 3\n"
                + "com.alpha.game 10502 " + (OLD + 1) + " org.vendor.ns.MainActivity\n"
                + "com.legacy.game 10503 " + (OLD + 3) + " com.legacy.game.Legacy\n"
                + "com.zeta.game 10501 " + (OLD + 2) + " com.zeta.game.Entry\n", "--installed");
        assert queried == 1 && checked == 3 && installs == 3;

        resetInstalled();
        check("games 0\n", "--installed");
        assert queried == 1 && checked == 0 && installs == 0;

        resetInstalled();
        addInstalled("com.example.good", "com.example.good.Main", 10500, OLD);
        ResolveInfo r = addInstalled("com.example.system", "com.example.system.Main", 11001, OLD);
        r.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_SYSTEM;
        packages.get("com.example.system").applicationInfo.flags |= ApplicationInfo.FLAG_SYSTEM;

        r = addInstalled("com.example.updated", "com.example.updated.Main", 11002, OLD);
        r.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_UPDATED_SYSTEM_APP;
        packages.get("com.example.updated").applicationInfo.flags |= ApplicationInfo.FLAG_UPDATED_SYSTEM_APP;

        r = addInstalled("com.example.debug", "com.example.debug.Main", 11003, OLD);
        r.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_DEBUGGABLE;
        packages.get("com.example.debug").applicationInfo.flags |= ApplicationInfo.FLAG_DEBUGGABLE;

        r = addInstalled("com.example.test", "com.example.test.Main", 11004, OLD);
        r.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_TEST_ONLY;
        packages.get("com.example.test").applicationInfo.flags |= ApplicationInfo.FLAG_TEST_ONLY;

        r = addInstalled("com.example.suspended", "com.example.suspended.Main", 11005, OLD);
        r.activityInfo.applicationInfo.flags |= ApplicationInfo.FLAG_SUSPENDED;
        packages.get("com.example.suspended").applicationInfo.flags |= ApplicationInfo.FLAG_SUSPENDED;

        r = addInstalled("com.example.notinstalled", "com.example.notinstalled.Main", 11006, OLD);
        r.activityInfo.applicationInfo.flags &= ~ApplicationInfo.FLAG_INSTALLED;
        packages.get("com.example.notinstalled").applicationInfo.flags &= ~ApplicationInfo.FLAG_INSTALLED;

        r = addInstalled("com.example.disabled", "com.example.disabled.Main", 11007, OLD);
        r.activityInfo.applicationInfo.enabled = false;
        packages.get("com.example.disabled").applicationInfo.enabled = false;

        r = addInstalled("com.example.nongame", "com.example.nongame.Main", 11008, OLD);
        r.activityInfo.applicationInfo.category = -1;
        packages.get("com.example.nongame").applicationInfo.category = -1;

        r = addInstalled("com.example.uidlow", "com.example.uidlow.Main", 11009, OLD);
        r.activityInfo.applicationInfo.uid = 999;
        packages.get("com.example.uidlow").applicationInfo.uid = 999;

        r = addInstalled("com.example.uidhigh", "com.example.uidhigh.Main", 11010, OLD);
        r.activityInfo.applicationInfo.uid = 20000;
        packages.get("com.example.uidhigh").applicationInfo.uid = 20000;

        r = addInstalled("com.example.rowpkg", "com.example.rowpkg.Main", 11011, OLD);
        r.activityInfo.applicationInfo.packageName = "com.example.wrong";

        r = addInstalled("com.example.pkpkg1", "com.example.pkpkg1.Main", 11012, OLD);
        packages.get("com.example.pkpkg1").packageName = "com.example.mismatch";

        r = addInstalled("com.example.pkpkg2", "com.example.pkpkg2.Main", 11013, OLD);
        packages.get("com.example.pkpkg2").applicationInfo.packageName = "com.example.mismatch";

        r = addInstalled("com.example.rowexport", "com.example.rowexport.Main", 11014, OLD);
        r.activityInfo.exported = false;

        r = addInstalled("com.example.rowenabled", "com.example.rowenabled.Main", 11015, OLD);
        r.activityInfo.enabled = false;

        r = addInstalled("com.example.pkdisabled", "com.example.pkdisabled.Main", 11016, OLD);
        packages.get("com.example.pkdisabled").applicationInfo.enabled = false;

        r = addInstalled("com.example.pknongame", "com.example.pknongame.Main", 11017, OLD);
        packages.get("com.example.pknongame").applicationInfo.category = -1;

        r = addInstalled("com.example.rowuid", "com.example.rowuid.Main", 11018, OLD);
        r.activityInfo.applicationInfo.uid = 11099;

        addInstalled("com.example.timezero", "com.example.timezero.Main", 11020, 0L);
        addInstalled("com.example.timeneg", "com.example.timeneg.Main", 11021, -5L);
        addInstalled("com.example.timefuture", "com.example.timefuture.Main", 11022,
                System.currentTimeMillis() + 3600000L);

        addInstalled("com.example.installer", "com.example.installer.Main", 11023, OLD);
        InstallSourceInfo bad = new InstallSourceInfo();
        bad.installer = "other.store";
        bad.initiator = "com.android.vending";
        bad.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        sourceOverrides.put("com.example.installer", bad);

        addInstalled("com.example.initiator", "com.example.initiator.Main", 11024, OLD);
        bad = new InstallSourceInfo();
        bad.installer = bad.initiator = "com.android.vending";
        bad.initiator = "other.initiator";
        bad.source = PackageInstaller.PACKAGE_SOURCE_STORE;
        sourceOverrides.put("com.example.initiator", bad);

        addInstalled("com.example.source", "com.example.source.Main", 11025, OLD);
        bad = new InstallSourceInfo();
        bad.installer = bad.initiator = "com.android.vending";
        bad.source = 3;
        sourceOverrides.put("com.example.source", bad);

        addRow("com.example.badclassnull", null, 11101);
        addRow("com.example.badclassrel", ".Relative.Main", 11102);
        addRow("com.example.badclassnodot", "NoDot", 11103);
        addRow("com.example.badclassdollar", "com.example.Bad$Inner", 11104);
        addRow("com.example.badclassshell", "com.example.Bad;rm", 11105);
        addRow("com.example.badclassspace", "com.example.Bad Name", 11106);
        addRow("com.example.badclassunicode", "com.example.\u00e9", 11107);
        addRow("com.example.badclasslong", "com.example." + "A".repeat(250), 11108);

        List<String> badNames = List.of(
                "com.yuurewards.app", "com.yuurewards.app.child",
                "android.bad", "com.android.bad", "com.android",
                "com.google.android", "com.google.android.bad", "com.google.android.gms.game",
                "bad", "com..bad", "1com.bad", "com.example.Bad-Name",
                "com.example.\u00e9", "com.example.bad\nname",
                "com.example." + "a".repeat(160));
        for (int i = 0; i < badNames.size(); i++) {
            addRow(badNames.get(i), "com.example.Main", 11200 + i);
        }

        rows.add(null);
        rows.add(new ResolveInfo());
        ResolveInfo noApp = new ResolveInfo();
        noApp.activityInfo = new ActivityInfo();
        noApp.activityInfo.exported = noApp.activityInfo.enabled = true;
        noApp.activityInfo.packageName = "com.example.noapp";
        noApp.activityInfo.name = "com.example.noapp.Main";
        rows.add(noApp);

        check("games 1\ncom.example.good 10500 " + OLD + " com.example.good.Main\n", "--installed");
        assert queried == 1 && checked > 1;

        resetInstalled();
        addInstalled("com.shared.two", "com.shared.two.Main", 10600, OLD);
        addInstalled("com.shared.one", "com.shared.one.Main", 10600, OLD);
        addInstalled("com.example.good", "com.example.good.Main", 10601, OLD);
        addInstalled("com.missing.owner", "com.missing.owner.Main", 10602, OLD);
        uidOverrides.put(10602, null);
        addInstalled("com.wrong.owner", "com.wrong.owner.Main", 10603, OLD);
        uidOverrides.put(10603, new String[]{"com.other.pkg"});
        check("games 1\ncom.example.good 10601 " + OLD + " com.example.good.Main\n", "--installed");

        resetInstalled();
        addInstalled("com.dup.game", "com.dup.game.Main", 10700, OLD);
        addRow("com.dup.game", "com.dup.game.Main", 10700);
        check("games 1\ncom.dup.game 10700 " + OLD + " com.dup.game.Main\n", "--installed");

        resetInstalled();
        addInstalled("com.aaa.good", "com.aaa.good.Main", 10701, OLD);
        addInstalled("com.dup.game", "com.dup.game.Main", 10702, OLD);
        addRow("com.dup.game", "com.dup.game.Other", 10702);
        addRow("com.dup.game", "com.dup.game.Main", 10702);
        addInstalled("com.mixed.one", "com.mixed.one.Main", 10703, OLD);
        addRow("com.mixed.one", "com.mixed.one.Main$Inner", 10703);
        addRow("com.mixed.two", "com.mixed.two.Main$Inner", 10704);
        addInstalled("com.mixed.two", "com.mixed.two.Main", 10704, OLD);
        check("games 1\ncom.aaa.good 10701 " + OLD + " com.aaa.good.Main\n", "--installed");

        resetInstalled();
        task.taskId = 78;
        check("unavailable\n", "--installed");
        assert queried == 0;
        for (boolean home : new boolean[]{true, false}) {
            for (int i = 0; i < 14; i++) {
                resetInstalled();
                if (home) {
                    task.baseActivity = new ComponentName("com.yuurewards.app", "com.dfg.anfield.activity.MainActivity");
                    task.numActivities = 2;
                    task.isTopActivityTransparent = true;
                }
                addInstalled("com.z.game", "com.z.game.Main", 10706, OLD);
                addInstalled("com.a.game", "com.a.game.Main", 10705, OLD);
                String list = "games 2\ncom.a.game 10705 " + OLD + " com.a.game.Main\n"
                        + "com.z.game 10706 " + OLD + " com.z.game.Main\n";
                byte[] digest = MessageDigest.getInstance("SHA-256").digest(list.getBytes(StandardCharsets.US_ASCII));
                request = ByteBuffer.allocate(42).putInt(77).put((byte) 1)
                        .put(digest).put((byte) 1).putInt(30000).array();
                switch (i) {
                    case 1 -> request[4] = 2;
                    case 2 -> request[36] ^= 1;
                    case 3 -> change = () -> task.taskId++;
                    case 4 -> change = () -> locked = true;
                    case 5 -> change = () -> task.topActivity = new ComponentName("other.pkg", "other.Main");
                    case 6 -> ByteBuffer.wrap(request).putInt(38, 0);
                    case 7 -> ByteBuffer.wrap(request).putInt(38, 60001);
                    case 8 -> launchResult = -1;
                    case 9 -> addRow("com.z.game", "com.z.game.Main$Other", 10706);
                    case 10 -> request[37] = 0;
                    case 11 -> onRelease = () -> task.taskId++;
                    case 12 -> onRelease = () -> locked = true;
                    case 13 -> {
                        ByteBuffer.wrap(request).putInt(38, 300);
                        onRelease = () -> SystemClock.elapsed += 300;
                    }
                }
                check(i == 0 ? "VS" : (i >= 6 && i != 9 ? "V" : ""), home ? "--start-home" : "--start");
                assert launches == ((i == 0 || i == 8) ? 1 : 0);
            }
        }

        switchReject(() -> task.taskId++);
        switchReject(() -> task.topActivity = new ComponentName("com.yuurewards.app", ".Login"));
        switchReject(() -> task.isVisible = false);
        switchReject(() -> task.isFocused = false);
        switchReject(() -> asleep = true);
        switchReject(() -> task.isVisibleRequested = false);
        switchReject(() -> task.baseActivity = new ComponentName("other.app", "other.Main"));
        switchReject(() -> task.isTopActivityTransparent = true);
        switchReject(() -> task.isActivityStackTransparent = true);
        switchReject(() -> showing = true);
        switchReject(() -> locked = true);
        switchReject(() -> ActivityManager.user = 10);
        switchReject(() -> task.mode = 6);
        switchReject(() -> task.displayId = 1);
        switchReject(() -> ActivityTaskManager.service = () -> null);
        switchReject(() -> SystemClock.elapsed += 8000);

        resetInstalled();
        StringBuilder expected = new StringBuilder("games 32\n");
        for (int i = 0; i < 32; i++) {
            String name = "com.example.game" + (i < 10 ? "0" : "") + i;
            int uid = 11000 + i;
            addInstalled(name, name + ".Main", uid, OLD);
            expected.append(name).append(' ').append(uid).append(' ').append(OLD)
                    .append(' ').append(name).append(".Main\n");
        }
        check(expected.toString(), "--installed");
        assert queried == 1 && checked == 32 && installs == 32;

        resetInstalled();
        for (int i = 0; i < 33; i++) {
            String name = "com.example.game" + (i < 10 ? "0" : "") + i;
            addInstalled(name, name + ".Main", 11000 + i, OLD);
        }
        check("", "--installed");

        resetInstalled();
        addInstalled("com.example.one", "com.example.one.Main", 11500, OLD);
        for (int i = 0; i < 1024; i++) rows.add(null);
        check("", "--installed");
        assert queried == 1 && checked == 0 && installs == 0;

        resetInstalled();
        addInstalled("com.example.one", "com.example.one.Main", 11500, OLD);
        for (int i = 0; i < 1023; i++) rows.add(null);
        check("games 1\ncom.example.one 11500 " + OLD + " com.example.one.Main\n", "--installed");
    }

    public static void main(String[] args) throws Exception { new VerifyGame().run(); }
}
