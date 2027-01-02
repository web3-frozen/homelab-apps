// Offline only. None of the stand-in services are packaged in the DEX.
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.os.IBinder;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;
import homelab.android.SeekerDisplay;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.PrintStream;

public final class VerifyDisplay implements IBinder, IPowerManager, IWindowManager, ITrustManager {
    private boolean interactive = true, showing;
    private int signals, inspected;
    private final ActivityTaskManager.RootTaskInfo task = new ActivityTaskManager.RootTaskInfo();
    private final ComponentName home = new ComponentName("com.yuurewards.app", ".Main");

    public boolean isDisplayInteractive(int id) { assert id == 0; return interactive; }
    public boolean isKeyguardLocked() { return showing; }
    private boolean locked, safeMode, coverTest;
    private int requests;
    private Runnable onRequest;
    public boolean isSafeModeEnabled() { assert coverTest; return safeMode; }
    public boolean isDeviceLocked(int user, int display) {
        assert coverTest && user == 0 && display == 0;
        return locked;
    }
    public void dismissKeyguard(com.android.internal.policy.IKeyguardDismissCallback callback,
            CharSequence message) {
        assert callback == null && message == null && interactive && showing && !locked;
        assert !safeMode && ActivityManager.user == 0 && ++requests == 1;
        onRequest.run();
    }
    public void userActivity(int id, long time, int event, int flags) {
        assert interactive && !showing && id == 0 && time == 800 && event == 0 && flags == 0;
        signals++;
    }

    private void check(int reply, Runnable transition, String expected) throws Exception {
        task.isRunning = true;
        task.mode = 1;
        task.taskId = 7;
        task.userId = task.displayId = ActivityManager.user = 0;
        task.topActivity = home;
        SystemClock.elapsed = 100;
        interactive = true;
        showing = false;
        int initial = signals;
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        System.setOut(new PrintStream(output));
        System.setIn(new InputStream() {
            public int read() {
                assert output.toString().equals("R");
                transition.run();
                return reply;
            }
        });
        SeekerDisplay.main(new String[0]);
        assert output.toString().equals(expected);
        assert signals == initial + (expected.equals("Ractivity\n") ? 1 : 0);
    }

    private void cover(String scenario, String expected, int calls) throws Exception {
        boolean asleep = scenario.startsWith("sleep");
        interactive = !asleep;
        locked = scenario.endsWith("locked");
        safeMode = scenario.equals("safe");
        showing = !scenario.equals("clear");
        task.isRunning = true;
        task.mode = 1;
        task.taskId = 7;
        task.userId = task.displayId = ActivityManager.user = 0;
        task.baseActivity = new ComponentName("com.yuurewards.app","com.dfg.anfield.activity.MainActivity");
        task.topActivity = new ComponentName("com.yuurewards.app","io.adjoe.sdk.internal.AdjoeActivity");
        if (scenario.equals("home")) task.topActivity = task.baseActivity;
        if (scenario.equals("other")) task.topActivity = new ComponentName("private.app","io.adjoe.sdk.internal.AdjoeActivity");
        if (scenario.equals("login")) task.topActivity = new ComponentName("com.yuurewards.app",".Login");
        if (scenario.equals("base")) task.baseActivity = homeOther();
        if (scenario.equals("user")) ActivityManager.user = 10;
        if (scenario.equals("display")) task.displayId = 1;
        if (scenario.equals("split")) task.mode = 6;
        if (scenario.equals("asleep")) interactive = false;
        if (scenario.equals("sleep_awake")) interactive = true;
        requests = inspected = 0;
        SystemClock.elapsed = 100;
        ActivityTaskManager.service = () -> {
            assert !locked && !safeMode && ActivityManager.user == 0;
            inspected++;
            if (inspected == 2) {
                if (scenario.equals("changed")) task.taskId++;
                if (scenario.equals("revoke")) locked = true;
                if (scenario.equals("slow")) SystemClock.elapsed += 3000;
                if (scenario.equals("user_switch")) ActivityManager.user = 10;
                if (scenario.equals("off")) interactive = false;
            }
            return task;
        };
        onRequest = () -> {
            if (!scenario.equals("stay")) showing = false;
            if (scenario.equals("during")) locked = true;
        };
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        System.setOut(new PrintStream(output));
        SeekerDisplay.main(new String[]{asleep ? "--check-asleep" : "--trusted-cover"});
        assert output.toString().equals(expected) && requests == calls : scenario;
        if (scenario.endsWith("locked") || scenario.equals("safe") || scenario.equals("user")) {
            assert inspected == 0;
        }
    }

    private static ComponentName homeOther() { return new ComponentName("other.app", ".Main"); }

    private void run() throws Exception {
        for (String name : new String[]{"power", "window"}) ServiceManager.services.put(name, this);
        ActivityTaskManager.service = () -> { inspected++; return task; };
        SeekerDisplay.main(new String[]{"invalid"});
        interactive = false;
        SeekerDisplay.main(new String[0]);
        interactive = showing = true;
        SeekerDisplay.main(new String[0]);
        assert inspected == 0 && signals == 0;
        check(-1, () -> {}, "R");
        check(0, () -> {}, "R");
        check(1, () -> showing = true, "R");
        check(1, () -> interactive = false, "R");
        check(1, () -> task.isRunning = false, "R");
        check(1, () -> task.userId = 10, "R");
        check(1, () -> task.displayId = 2, "R");
        check(1, () -> task.mode = 6, "R");
        check(1, () -> ActivityManager.user = 10, "R");
        check(1, () -> task.taskId++, "R");
        check(1, () -> task.topActivity = new ComponentName("other.app", ".Main"), "R");
        check(1, () -> task.topActivity = new ComponentName("com.yuurewards.app", ".Login"), "R");
        check(1, () -> task.topActivity = new ComponentName("com.yuurewards.app", ".Other"), "R");
        check(1, () -> SystemClock.elapsed += 12000, "R");
        assert signals == 0;
        check(1, () -> {}, "Ractivity\n");
        ServiceManager.services.put("trust", this);
        coverTest = true;
        for (String scenario : new String[]{"safe","user","other","login","base","display","split",
                "changed","revoke","slow","user_switch","off","asleep","sleep_awake","clear"}) {
            cover(scenario, "unavailable\n", 0);
        }
        cover("locked", "device_locked\n", 0);
        cover("sleep_locked", "device_locked\n", 0);
        cover("sleep", "asleep\n", 0);
        cover("during", "", 1);
        cover("stay", "", 1);
        cover("home", "dismissed\n", 1);
        cover("play", "dismissed\n", 1);
        assert signals == 1;
    }

    public static void main(String[] args) throws Exception {
        if (!VerifyDisplay.class.desiredAssertionStatus()) throw new AssertionError();
        new VerifyDisplay().run();
    }
}
