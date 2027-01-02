// Runs once as the existing authorized USB shell. No app, receiver, timer or input event.
package homelab.android;

import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.TaskInfo;
import android.app.trust.ITrustManager;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;

public final class SeekerDisplay {
    private SeekerDisplay() {}

    private static boolean trusted(ITrustManager trust, IWindowManager windows) throws Exception {
        return ActivityManager.getCurrentUser() == 0 && !windows.isSafeModeEnabled()
                && !trust.isDeviceLocked(0, 0) && ActivityManager.getCurrentUser() == 0;
    }

    // A visible keyguard is different from a user that requires authentication.
    // Never inspect tasks on a locked user. No accessibility, pixels or key events.
    private static String trustedTask(IPowerManager power, IWindowManager windows,
            ITrustManager trust, boolean asleep) throws Exception {
        if (!trusted(trust, windows) || power.isDisplayInteractive(0) == asleep
                || (!asleep && !windows.isKeyguardLocked())) return null;
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || top.taskId <= 0 || top.userId != 0
                || top.displayId != 0 || top.getWindowingMode() != 1
                || top.topActivity == null || top.baseActivity == null
                || !"com.yuurewards.app".equals(top.baseActivity.getPackageName())
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())) return null;
        String activity = top.topActivity.getClassName();
        if (!"io.adjoe.sdk.internal.AdjoeActivity".equals(activity)
                && !"com.dfg.anfield.activity.MainActivity".equals(activity)) return null;
        return top.taskId + ":" + activity;
    }

    private static void resume(IPowerManager power, IWindowManager windows, boolean asleep)
            throws Exception {
        long start = SystemClock.elapsedRealtime();
        ITrustManager trust = ITrustManager.Stub.asInterface(ServiceManager.getService("trust"));
        if (ActivityManager.getCurrentUser() != 0 || windows.isSafeModeEnabled()) {
            System.out.println("unavailable");
            return;
        }
        if (trust.isDeviceLocked(0, 0)) {
            boolean locked = windows.isKeyguardLocked() && trust.isDeviceLocked(0, 0)
                    && ActivityManager.getCurrentUser() == 0;
            System.out.println(locked ? "device_locked" : "unavailable");
            return;
        }
        String task = trustedTask(power, windows, trust, asleep);
        if (task == null || !task.equals(trustedTask(power, windows, trust, asleep))
                || power.isDisplayInteractive(0) == asleep || (!asleep && !windows.isKeyguardLocked())
                || !trusted(trust, windows) || SystemClock.elapsedRealtime() - start >= 3000) {
            System.out.println("unavailable");
            return;
        }
        if (asleep) {
            System.out.println("asleep");
            return;
        }
        // Android makes the final decision. If trust expires during the call
        // it can still require local credentials. Never issue a second request.
        windows.dismissKeyguard(null, null);
        for (int i = 0; i < 20; i++) {
            if (!trusted(trust, windows) || !power.isDisplayInteractive(0)
                    || SystemClock.elapsedRealtime() - start >= 5500) return;
            if (!windows.isKeyguardLocked()) {
                System.out.println("dismissed");
                return;
            }
            SystemClock.sleep(100);
        }
    }

    private static TaskInfo current(IPowerManager power, IWindowManager windows) throws Exception {
        if (ActivityManager.getCurrentUser() != 0 || !power.isDisplayInteractive(0)
                || windows.isKeyguardLocked()) {
            return null;
        }
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || top.userId != 0 || top.displayId != 0
                || top.taskId < 0 || top.getWindowingMode() != 1 // WINDOWING_MODE_FULLSCREEN
                || top.topActivity == null
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())
                || top.topActivity.getClassName().matches(
                        "(?i).*(auth|credential|signin|login|password|account|otp).*")) {
            return null;
        }
        return top;
    }

    public static void main(String[] args) throws Exception {
        boolean checkSleep = args.length == 1 && "--check-asleep".equals(args[0]);
        boolean cover = args.length == 1 && "--trusted-cover".equals(args[0]);
        if (args.length != 0 && !checkSleep && !cover) return;
        IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
        IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
        if (checkSleep || cover) {
            resume(power, windows, checkSleep);
            return;
        }
        TaskInfo before = current(power, windows);
        if (before == null) return;
        int id = before.taskId;
        String activity = before.topActivity.getClassName();
        long start = SystemClock.elapsedRealtime();
        // Wait for the controller to verify the same public window after ART startup.
        System.out.print("R");
        System.out.flush();
        if (System.in.read() != 1) return;
        TaskInfo after = current(power, windows);
        if (after == null || after.taskId != id || !activity.equals(after.topActivity.getClassName())
                || !power.isDisplayInteractive(0) || windows.isKeyguardLocked()
                || ActivityManager.getCurrentUser() != 0
                || SystemClock.elapsedRealtime() - start >= 12000) {
            return;
        }
        // Display 0, USER_ACTIVITY_EVENT_OTHER, no flags. Android ignores
        // activity if the display went to sleep.
        power.userActivity(0, SystemClock.uptimeMillis(), 0, 0);
        System.out.println("activity");
    }
}
