package android.app.trust;
import android.os.IBinder;
public interface ITrustManager {
    boolean isDeviceLocked(int userId, int deviceId);
    abstract class Stub {
        public static ITrustManager asInterface(IBinder binder) { return (ITrustManager) binder; }
    }
}
