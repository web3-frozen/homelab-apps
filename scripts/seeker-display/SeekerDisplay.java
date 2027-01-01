// Runs once as the existing authorized USB shell. No app, receiver, timer or input event.
package homelab.android;

import android.app.ActivityManager;
import android.app.ActivityTaskManager;
import android.app.TaskInfo;
import android.os.IPowerManager;
import android.os.ServiceManager;
import android.os.SystemClock;
import android.view.IWindowManager;

public final class SeekerDisplay {
    private SeekerDisplay() {}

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
        if (args.length != 0) return;
        IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
        IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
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
