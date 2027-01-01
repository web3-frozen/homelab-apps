package android.accessibilityservice;
public class AccessibilityServiceInfo {
    public static final int FLAG_RETRIEVE_INTERACTIVE_WINDOWS = 64;
    public static final int CAPABILITY_CAN_RETRIEVE_WINDOW_CONTENT = 1, FEEDBACK_GENERIC = 16,
            FLAG_INCLUDE_NOT_IMPORTANT_VIEWS = 2, FLAG_REPORT_VIEW_IDS = 16;
    public int flags, eventTypes, feedbackType, capabilities;
    public boolean tool = true;
    public void setCapabilities(int value) { capabilities = value; }
    public void setAccessibilityTool(boolean value) { tool = value; }
}
