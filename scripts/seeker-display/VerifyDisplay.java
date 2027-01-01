// Offline only. None of the stand-in services are packaged in the DEX.
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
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

public final class VerifyDisplay implements IBinder, IPowerManager, IWindowManager {
    private boolean interactive = true, showing;
    private int signals, inspected;
    private final ActivityTaskManager.RootTaskInfo task = new ActivityTaskManager.RootTaskInfo();
    private final ComponentName home = new ComponentName("com.yuurewards.app", ".Main");

    public boolean isDisplayInteractive(int id) { assert id == 0; return interactive; }
    public boolean isKeyguardLocked() { return showing; }
    public boolean isSafeModeEnabled() { throw new AssertionError("Unexpected safe mode check"); }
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
    }

    public static void main(String[] args) throws Exception {
        if (!VerifyDisplay.class.desiredAssertionStatus()) throw new AssertionError();
        new VerifyDisplay().run();
    }
}
