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

    private static boolean yuuOnTop() throws Exception {
        TaskInfo top = ActivityTaskManager.getService().getFocusedRootTaskInfo();
        return top != null && top.isRunning && top.userId == 0 && top.displayId == 0
                && top.getWindowingMode() == 1 // WINDOWING_MODE_FULLSCREEN
                && top.topActivity != null
                && "com.yuurewards.app".equals(top.topActivity.getPackageName())
                && !top.topActivity.getClassName().matches(
                        "(?i).*(auth|credential|signin|login|password|account|otp).*");
    }

    public static void main(String[] args) throws Exception {
        boolean resume = args.length == 1 && "resume".equals(args[0]);
        if ((!resume && args.length != 0) || ActivityManager.getCurrentUser() != 0) {
            return;
        }
        IPowerManager power = IPowerManager.Stub.asInterface(ServiceManager.getService("power"));
        IWindowManager windows = IWindowManager.Stub.asInterface(ServiceManager.getService("window"));
        if (!power.isDisplayInteractive(0) || windows.isKeyguardLocked() != resume) {
            return;
        }
        if (resume) {
            // The same trust check as KeyguardManager.isDeviceLocked(). Never
            // read the task or ask Android to dismiss an authentication challenge.
            ITrustManager trust = ITrustManager.Stub.asInterface(ServiceManager.getService("trust"));
            if (trust.isDeviceLocked(0, 0)) {
                System.out.println("local");
                return;
            }
            if (!yuuOnTop() || !power.isDisplayInteractive(0) || !windows.isKeyguardLocked()
                    || ActivityManager.getCurrentUser() != 0 || trust.isDeviceLocked(0, 0)) {
                return;
            }
            // Standard Android dismissal request. Android can still refuse.
            windows.dismissKeyguard(null, null);
            System.out.println("requested");
            return;
        }
        if (!yuuOnTop() || !power.isDisplayInteractive(0) || windows.isKeyguardLocked()) {
            return;
        }
        // Display 0, USER_ACTIVITY_EVENT_OTHER, no flags. Android ignores
        // activity if the display went to sleep.
        power.userActivity(0, SystemClock.uptimeMillis(), 0, 0);
        System.out.println("activity");
    }
}
