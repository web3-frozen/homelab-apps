package android.app;
import android.content.ComponentName;
public class TaskInfo {
    public int userId, displayId, taskId;
    public boolean isRunning, isVisible;
    public ComponentName topActivity, baseActivity;
    public int mode;
    public int getWindowingMode() { return mode; }
}
