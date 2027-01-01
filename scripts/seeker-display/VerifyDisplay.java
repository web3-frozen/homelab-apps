// Offline only. None of the stand-in services are packaged in the DEX.
import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.trust.ITrustManager;
import android.content.ComponentName;
import android.os.IBinder;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.view.IWindowManager;
import com.android.internal.policy.IKeyguardDismissCallback;
import homelab.android.SeekerDisplay;

public final class VerifyDisplay implements IBinder, IPowerManager, IWindowManager, ITrustManager {
    private boolean interactive = true, showing, locked, lockDuringCheck;
    private int signals, requests, inspected;
    private final ActivityTaskManager.RootTaskInfo task = new ActivityTaskManager.RootTaskInfo();

    public boolean isDisplayInteractive(int id) { assert id == 0; return interactive; }
    public boolean isKeyguardLocked() { return showing; }
    public boolean isDeviceLocked(int user, int id) { assert user == 0 && id == 0; return locked; }
    public void userActivity(int id, long time, int event, int flags) {
        assert interactive && !showing && id == 0 && time == 800 && event == 0 && flags == 0;
        signals++;
    }
    public void dismissKeyguard(IKeyguardDismissCallback callback, CharSequence message) {
        assert interactive && showing && !locked && callback == null && message == null;
        requests++;
    }

    private void run() throws Exception {
        for (String name : new String[]{"power", "window", "trust"}) ServiceManager.services.put(name, this);
        ActivityTaskManager.service = () -> {
            inspected++;
            if (lockDuringCheck) locked = true;
            return task;
        };
        task.isRunning = true;
        task.mode = 1;
        ComponentName home = new ComponentName("com.yuurewards.app", ".Main");
        task.topActivity = home;
        String[] activity = {}, resume = {"resume"};
        SeekerDisplay.main(new String[]{"invalid"});
        SeekerDisplay.main(resume);
        interactive = false;
        SeekerDisplay.main(activity);
        interactive = true;
        showing = locked = true;
        SeekerDisplay.main(activity);
        SeekerDisplay.main(resume);
        assert inspected == 0 && signals == 0 && requests == 0;

        locked = false;
        task.topActivity = new ComponentName("other.app", ".Main");
        SeekerDisplay.main(resume);
        task.topActivity = new ComponentName("com.yuurewards.app", ".LoginActivity");
        SeekerDisplay.main(resume);
        task.topActivity = home;
        task.userId = 10;
        SeekerDisplay.main(resume);
        task.userId = 0;
        task.displayId = 2;
        SeekerDisplay.main(resume);
        task.displayId = 0;
        task.mode = 6;
        SeekerDisplay.main(resume);
        task.mode = 1;
        ActivityManager.user = 10;
        SeekerDisplay.main(resume);
        ActivityManager.user = 0;
        lockDuringCheck = true;
        SeekerDisplay.main(resume);
        assert locked && requests == 0 && signals == 0;

        locked = lockDuringCheck = false;
        SeekerDisplay.main(resume);
        showing = false;
        SeekerDisplay.main(activity);
        assert requests == 1 && signals == 1;
    }

    public static void main(String[] args) throws Exception {
        if (!VerifyDisplay.class.desiredAssertionStatus()) throw new AssertionError();
        new VerifyDisplay().run();
    }
}
