package android.view;
import android.os.IBinder;
import com.android.internal.policy.IKeyguardDismissCallback;
public interface IWindowManager {
    boolean isKeyguardLocked();
    void dismissKeyguard(IKeyguardDismissCallback callback, CharSequence message);
    abstract class Stub {
        public static IWindowManager asInterface(IBinder binder) { return (IWindowManager) binder; }
    }
}
