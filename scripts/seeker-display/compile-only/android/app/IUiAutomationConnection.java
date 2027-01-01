package android.app;
import android.accessibilityservice.IAccessibilityServiceClient;
import android.os.RemoteException;
public interface IUiAutomationConnection {
    void connect(IAccessibilityServiceClient client, int flags) throws RemoteException;
    void disconnect() throws RemoteException;
    class Default implements IUiAutomationConnection {
        public void connect(IAccessibilityServiceClient client, int flags) throws RemoteException {
            throw new AssertionError("Unexpected connect");
        }
        public void disconnect() throws RemoteException { throw new AssertionError("Unexpected disconnect"); }
    }
}
