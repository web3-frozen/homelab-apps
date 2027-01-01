package android.app;
import android.content.ComponentName;
public class TaskInfo {
    public int userId, displayId, taskId;
    public boolean isRunning, isVisible;
    public int numActivities;
    public boolean isFocused, isVisibleRequested, isTopActivityTransparent, isActivityStackTransparent;
    public ComponentName topActivity, baseActivity;
    public int mode;
    public int getWindowingMode() { return mode; }
}
