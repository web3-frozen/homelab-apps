package android.view.accessibility;
import android.graphics.Rect;
public class AccessibilityNodeInfo {
    public int id = 31;
    public String pkg = "example.game", text = "Play";
    public boolean enabled = true, sensitive, password, editable;
    public AccessibilityNodeInfo child;
    public int getWindowId() { return id; }
    public CharSequence getPackageName() { return pkg; }
    public CharSequence getClassName() { return "android.widget.Button"; }
    public CharSequence getText() { return text; }
    public CharSequence getContentDescription() { return null; }
    public CharSequence getHintText() { return null; }
    public String getViewIdResourceName() { return null; }
    public boolean isPassword() { return password; }
    public boolean isEditable() { return editable; }
    public boolean isAccessibilityDataSensitive() { return sensitive; }
    public void getBoundsInScreen(Rect b) { b.right = b.bottom = 100; }
    public int getChildCount() { return child == null ? 0 : 1; }
    public AccessibilityNodeInfo getChild(int index) { assert index == 0; return child; }
    public boolean isEnabled() { return enabled; }
    public boolean isClickable() { return true; }
    public boolean isSelected() { return false; }
    public boolean isVisibleToUser() { return true; }
}
