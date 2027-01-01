package android.window;
import android.util.Pair;
import android.view.InputWindowHandle;
public abstract class WindowInfosListener {
    public static final class DisplayInfo {}
    public static WindowInfosListener current;
    public abstract void onWindowInfosChanged(InputWindowHandle[] handles, DisplayInfo[] displays);
    public Pair<InputWindowHandle[], DisplayInfo[]> register() {
        assert current == null;
        current = this;
        return new Pair<>();
    }
    public void unregister() {
        assert current == this;
        current = null;
    }
    public static void changed() {
        current.onWindowInfosChanged(new InputWindowHandle[0], new DisplayInfo[0]);
    }
}
