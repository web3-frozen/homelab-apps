package android.view;
import android.os.Binder;
import android.os.IBinder;
import android.graphics.Rect;
public final class InputWindowHandle {
    public int ownerUid = 10600, displayId, inputConfig, layoutParamsFlags, layoutParamsType = 1;
    public final Rect frame = new Rect();
    public IBinder token = new Binder();
    public InputWindowHandle() { frame.right = 1200; frame.bottom = 2670; }
}
