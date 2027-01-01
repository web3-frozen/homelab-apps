package android.view.accessibility;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.accessibilityservice.IAccessibilityServiceClient;
import android.os.IBinder;
import android.os.RemoteException;
public interface IAccessibilityManager {
    void registerUiTestAutomationService(IBinder owner, IAccessibilityServiceClient client,
            AccessibilityServiceInfo info, int userId, int flags) throws RemoteException;
    void unregisterUiTestAutomationService(IAccessibilityServiceClient client) throws RemoteException;
    abstract class Stub {
        public static IAccessibilityManager asInterface(IBinder binder) { return (IAccessibilityManager) binder; }
    }
}
