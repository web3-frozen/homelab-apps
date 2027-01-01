package android.view;
import android.os.IBinder;
public interface IWindowManager {
    boolean isKeyguardLocked();
    abstract class Stub {
        public static IWindowManager asInterface(IBinder binder) { return (IWindowManager) binder; }
    }
}
