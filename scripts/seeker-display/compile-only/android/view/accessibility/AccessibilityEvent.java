package android.view.accessibility;
public final class AccessibilityEvent {
    public static final int TYPE_WINDOWS_CHANGED = 1 << 22, TYPE_WINDOW_STATE_CHANGED = 32,
            TYPE_WINDOW_CONTENT_CHANGED = 2048, TYPE_VIEW_TEXT_CHANGED = 16;
    public int getEventType() { return TYPE_WINDOW_CONTENT_CHANGED; }
}
