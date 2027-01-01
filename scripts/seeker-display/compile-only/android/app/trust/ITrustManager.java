package android.app.trust;
import android.os.IBinder;
public interface ITrustManager {
    boolean isDeviceLocked(int user, int device);
    abstract class Stub {
        public static ITrustManager asInterface(IBinder binder) { return (ITrustManager) binder; }
    }
}
