package android.view;
import android.os.IBinder;
public interface IWindowManager {
    boolean isKeyguardLocked();
    boolean isSafeModeEnabled();
    default void syncInputTransactions(boolean animations) { throw new AssertionError("Unexpected sync"); }
    default int getDefaultDisplayRotation() { throw new AssertionError("Unexpected rotation"); }
    abstract class Stub {
        public static IWindowManager asInterface(IBinder binder) { return (IWindowManager) binder; }
    }
}
