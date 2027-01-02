package android.app;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.accessibilityservice.IAccessibilityServiceClient;
import android.os.RemoteException;
import android.os.Looper;
import android.view.accessibility.*;
import java.util.ArrayList;
import java.util.List;
public final class UiAutomation {
    public static final int FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES = 1;
    public static final int FLAG_NOT_ACCESSIBILITY_TOOL = 4;
    public interface OnAccessibilityEventListener { void onAccessibilityEvent(AccessibilityEvent e); }
    public static OnAccessibilityEventListener listener;
    public static AccessibilityServiceInfo service;
    public static List<AccessibilityWindowInfo> windows;
    public static AccessibilityNodeInfo root;
    public static boolean connected, rejectFlags, cache;
    public static boolean timeout, busy;
    public static Runnable onIdle, onRoot;
    public static int queries, rootReads, clears;
    public static Runnable onQuery;
    private final IUiAutomationConnection connection;
    public static void reset(boolean landscape) {
        assert !connected && listener == null;
        android.os.Handler.reset();
        service = new AccessibilityServiceInfo();
        windows = new ArrayList<>();
        AccessibilityWindowInfo main = new AccessibilityWindowInfo();
        main.width = landscape ? 2670 : 1200;
        main.height = landscape ? 1200 : 2670;
        windows.add(main);
        root = new AccessibilityNodeInfo();
        rejectFlags = false;
        timeout = false;
        busy = false;
        onIdle = () -> {};
        onRoot = () -> {};
        cache = true;
        queries = rootReads = clears = 0;
        onQuery = () -> {};
    }
    public UiAutomation(Looper l, IUiAutomationConnection c) {
        assert l != null && c != null;
        android.os.Handler.observer = l;
        connection = c;
    }
    public void connectWithTimeout(int flags, long ms) throws Exception {
        assert !connected && flags == 5 && ms == 1500;
        connection.connect(new IAccessibilityServiceClient() {}, flags);
        if (timeout) throw new java.util.concurrent.TimeoutException();
        connected = true;
    }
    public void disconnect() throws RemoteException {
        assert connected;
        connection.disconnect();
        connected = false;
        listener = null;
    }
    public boolean clearCache() { assert connected; clears++; return cache; }
    public void waitForIdle(long idle, long deadline) throws java.util.concurrent.TimeoutException {
        assert connected && listener == null && idle == 175 && deadline == 1250;
        onIdle.run();
        if (busy) throw new java.util.concurrent.TimeoutException();
    }
    public void setOnAccessibilityEventListener(OnAccessibilityEventListener l) { listener = l; }
    public AccessibilityServiceInfo getServiceInfo() { assert connected; return service; }
    public List<AccessibilityWindowInfo> getWindows() {
        assert connected && clears > queries;
        queries++;
        onQuery.run();
        return windows;
    }
    public AccessibilityNodeInfo getRootInActiveWindow() {
        assert connected && listener != null;
        rootReads++;
        onRoot.run();
        return root;
    }
}
