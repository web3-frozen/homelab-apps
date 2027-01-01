// Short-lived accessibility observation on the authorized USB shell. The
// default test connection also restores rotation on disconnect. We never
// own rotation, so register and release only this observation session.
package homelab.android;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.accessibilityservice.IAccessibilityServiceClient;
import android.app.IUiAutomationConnection;
import android.app.UiAutomation;
import android.os.Binder;
import android.os.RemoteException;
import android.os.ServiceManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.IAccessibilityManager;

final class GameObserver extends IUiAutomationConnection.Default {
    static final int OPTIONS = UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES
            | UiAutomation.FLAG_NOT_ACCESSIBILITY_TOOL;
    static final int CHANGES = AccessibilityEvent.TYPE_WINDOWS_CHANGED
            | AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
            | AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED
            | AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED;
    private final Binder owner = new Binder();
    private final IAccessibilityManager manager = IAccessibilityManager.Stub.asInterface(
            ServiceManager.getService("accessibility"));
    private IAccessibilityServiceClient registered;

    @Override
    public synchronized void connect(IAccessibilityServiceClient client, int flags)
            throws RemoteException {
        if (client == null || registered != null || flags != OPTIONS) throw new IllegalStateException();
        AccessibilityServiceInfo info = new AccessibilityServiceInfo();
        info.flags = AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS
                | AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
                | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
        info.eventTypes = CHANGES;
        info.feedbackType = AccessibilityServiceInfo.FEEDBACK_GENERIC;
        info.setCapabilities(AccessibilityServiceInfo.CAPABILITY_CAN_RETRIEVE_WINDOW_CONTENT);
        info.setAccessibilityTool(false);
        manager.registerUiTestAutomationService(owner, client, info, 0, flags);
        registered = client;
    }

    @Override
    public synchronized void disconnect() throws RemoteException {
        if (registered != null) {
            manager.unregisterUiTestAutomationService(registered);
            registered = null;
        }
    }
}
