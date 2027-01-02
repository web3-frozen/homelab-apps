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
    private static long trustedTask(ITrustManager trust, IWindowManager windows) throws Exception {
        if (!trusted(trust, windows)) return -1;
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        if (top == null || !top.isRunning || top.taskId <= 0 || top.userId != 0
                || top.displayId != 0 || top.getWindowingMode() != 1
                || top.topActivity == null || top.baseActivity == null
                || !"com.yuurewards.app".equals(top.baseActivity.getPackageName())
                || !"com.yuurewards.app".equals(top.topActivity.getPackageName())) return -1;
        String activity = top.topActivity.getClassName();
        boolean play = "io.adjoe.sdk.internal.AdjoeActivity".equals(activity);
        if (!play && !"com.dfg.anfield.activity.MainActivity".equals(activity)) return -1;
        return ((long) top.taskId << 1) | (play ? 1 : 0);
    }

    private static void marker(int value) {
        System.out.write(value);
        System.out.flush();
    }

    private static void resume(IPowerManager power, IWindowManager windows) throws Exception {
        long start = SystemClock.elapsedRealtime();
        ITrustManager trust = ITrustManager.Stub.asInterface(ServiceManager.getService("trust"));
        if (ActivityManager.getCurrentUser() != 0 || windows.isSafeModeEnabled()) {
            marker('U');
            return;
        }
        if (trust.isDeviceLocked(0, 0)) {
            boolean locked = windows.isKeyguardLocked() && trust.isDeviceLocked(0, 0)
                    && ActivityManager.getCurrentUser() == 0;
            marker(locked ? 'L' : 'U');
            return;
        }
        // Keep the original task and page in one process across wake, the
        // controller's window checks and any system decision.
        long task = trustedTask(trust, windows);
        if (task < 0 || task != trustedTask(trust, windows) || !trusted(trust, windows)
                || SystemClock.elapsedRealtime() - start >= 3000) {
            marker('U');
            return;
        }
        marker(power.isDisplayInteractive(0) ? 'A' : 'S');
        if (System.in.read() != 1) return;
        if (!power.isDisplayInteractive(0) || trustedTask(trust, windows) != task
                || !trusted(trust, windows) || SystemClock.elapsedRealtime() - start >= 6000) {
            marker('U');
            return;
        }
        boolean covered = windows.isKeyguardLocked();
        if (covered) {
            // The controller verifies that the unoccluded system keyguard
            // owns focus and no foreign or unexpected window is visible.
            marker('C');
            if (System.in.read() != 2 || trustedTask(trust, windows) != task
                    || !power.isDisplayInteractive(0) || !windows.isKeyguardLocked()
                    || !trusted(trust, windows) || SystemClock.elapsedRealtime() - start >= 10000) return;
            // Android can still require local credentials if trust expires.
            windows.dismissKeyguard(null, null);
            for (int i = 0; i < 20 && windows.isKeyguardLocked(); i++) {
                if (!trusted(trust, windows) || !power.isDisplayInteractive(0)) return;
                SystemClock.sleep(100);
            }
        }
        if (windows.isKeyguardLocked() || !power.isDisplayInteractive(0)
                || trustedTask(trust, windows) != task || !trusted(trust, windows)
                || windows.isKeyguardLocked() || SystemClock.elapsedRealtime() - start >= 13000) return;
        // Only the controller sees this task ID. It binds the public page
        // check to the original task before acknowledging the command.
        java.io.DataOutputStream out = new java.io.DataOutputStream(System.out);
        out.writeByte(covered ? 'D' : 'O');
        out.writeLong(task);
        out.flush();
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
        boolean resume = args.length == 1 && "--trusted-resume".equals(args[0]);
        if (args.length != 0 && !resume) return;
        IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
        IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
        if (resume) {
            resume(power, windows);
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
