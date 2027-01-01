package android.window;
import android.content.ComponentName;
import android.hardware.HardwareBuffer;
import android.graphics.ColorSpace;
import android.graphics.Point;
public class TaskSnapshot {
    public boolean real = true;
    public ComponentName activity;
    public int rotation;
    public HardwareBuffer buffer = new HardwareBuffer();
    public Point size = new Point();
    public boolean isRealSnapshot() { return real; }
    public ComponentName getTopActivityComponent() { return activity; }
    public HardwareBuffer getHardwareBuffer() { return buffer; }
    public ColorSpace getColorSpace() { return null; }
    public Point getTaskSize() { return size; }
    public int getRotation() { return rotation; }
}
