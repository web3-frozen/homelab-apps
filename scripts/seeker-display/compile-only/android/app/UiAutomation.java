package android.app;
import android.accessibilityservice.AccessibilityServiceInfo;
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
    public static void reset(boolean landscape) {
        assert !connected && listener == null;
        service = new AccessibilityServiceInfo();
        windows = new ArrayList<>();
        AccessibilityWindowInfo main = new AccessibilityWindowInfo();
        main.width = landscape ? 2670 : 1200;
        main.height = landscape ? 1200 : 2670;
        windows.add(main);
        root = new AccessibilityNodeInfo();
        rejectFlags = false;
        cache = true;
    }
    public UiAutomation(Looper l, IUiAutomationConnection c) { assert l != null && c != null; }
    public void connectWithTimeout(int flags, long timeout) {
        assert !connected && flags == 5 && timeout == 1500;
        connected = true;
    }
    public void disconnect() { assert connected; connected = false; listener = null; }
    public boolean clearCache() { assert connected; return cache; }
    public void setOnAccessibilityEventListener(OnAccessibilityEventListener l) { listener = l; }
    public AccessibilityServiceInfo getServiceInfo() { assert connected; return service; }
    public void setServiceInfo(AccessibilityServiceInfo info) {
        service = rejectFlags ? new AccessibilityServiceInfo() : info;
    }
    public List<AccessibilityWindowInfo> getWindows() { assert connected; return windows; }
    public AccessibilityNodeInfo getRootInActiveWindow() {
        assert connected && listener != null;
        return root;
    }
}
