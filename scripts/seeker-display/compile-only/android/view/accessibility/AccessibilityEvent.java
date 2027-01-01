package android.view.accessibility;
public final class AccessibilityEvent {
    public static final int TYPE_WINDOWS_CHANGED = 1 << 22, TYPE_WINDOW_STATE_CHANGED = 32,
            TYPE_WINDOW_CONTENT_CHANGED = 2048, TYPE_VIEW_TEXT_CHANGED = 16;
    public static final int WINDOWS_CHANGE_ADDED = 1;
    public int type = TYPE_WINDOW_CONTENT_CHANGED, displayId, windowId = -1, changes;
    public int getEventType() { return type; }
    public int getWindowChanges() { return changes; }
    public int getDisplayId() { return displayId; }
    public int getWindowId() { return windowId; }
}
