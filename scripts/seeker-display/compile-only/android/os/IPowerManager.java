package android.os;
public interface IPowerManager {
    boolean isDisplayInteractive(int displayId);
    void userActivity(int displayId, long time, int event, int flags);
    abstract class Stub {
        public static IPowerManager asInterface(IBinder binder) { return (IPowerManager) binder; }
    }
}
