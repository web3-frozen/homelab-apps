package android.app;
import android.content.ComponentName;
public class TaskInfo {
    public int userId, displayId;
    public boolean isRunning;
    public ComponentName topActivity;
    public int mode;
    public int getWindowingMode() { return mode; }
}
