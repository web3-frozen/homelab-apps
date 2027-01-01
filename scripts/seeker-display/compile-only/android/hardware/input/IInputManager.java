package android.hardware.input;
import android.os.IBinder;
import android.view.InputEvent;
public interface IInputManager {
    boolean injectInputEventToTarget(InputEvent event, int mode, int targetUid);
    abstract class Stub {
        public static IInputManager asInterface(IBinder binder) { return (IInputManager) binder; }
    }
}
