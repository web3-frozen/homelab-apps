package android.window;
import android.util.Pair;
import android.view.InputWindowHandle;
public abstract class WindowInfosListener {
    public static final class DisplayInfo {}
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
        current.onWindowInfosChanged(new InputWindowHandle[]{foreground}, new DisplayInfo[0]);
    }
    public void unregister() {
        assert current == this;
        current = null;
    }
    public static void changed() {
        current.onWindowInfosChanged(new InputWindowHandle[0], new DisplayInfo[0]);
    }
}
