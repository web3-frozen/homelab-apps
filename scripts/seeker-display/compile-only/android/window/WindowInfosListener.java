package android.window;
import android.util.Pair;
import android.util.Size;
import android.graphics.Matrix;
import android.view.InputWindowHandle;
public abstract class WindowInfosListener {
    public static final class DisplayInfo {
        public int mDisplayId;
        public Size mLogicalSize = new Size();
        public Matrix mTransform = new Matrix();
    }
    public static DisplayInfo screen = new DisplayInfo();
    public static WindowInfosListener current;
    public static InputWindowHandle foreground = new InputWindowHandle();
    public static boolean silent;
    public abstract void onWindowInfosChanged(InputWindowHandle[] handles, DisplayInfo[] displays);
    public Pair<InputWindowHandle[], DisplayInfo[]> register() {
        assert current == null;
        current = this;
        if (!silent) report();
        return new Pair<>();
    }
    public static void report() {
        current.onWindowInfosChanged(new InputWindowHandle[]{foreground}, new DisplayInfo[]{screen});
    }
    public void unregister() {
        assert current == this;
        current = null;
    }
    public static void changed() {
        current.onWindowInfosChanged(new InputWindowHandle[0], new DisplayInfo[0]);
    }
}
