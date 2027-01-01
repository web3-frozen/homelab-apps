package android.view.accessibility;
import android.graphics.Rect;
public final class AccessibilityWindowInfo {
    public static final int TYPE_APPLICATION = 1, TYPE_SYSTEM = 3;
    public int type = TYPE_APPLICATION, width, height, id = 31;
    public boolean active = true;
    public int getDisplayId() { return 0; }
    public int getType() { return type; }
    public int getId() { return id; }
    public boolean isActive() { return active; }
    public boolean isFocused() { return active; }
    public void getBoundsInScreen(Rect b) { b.right = width; b.bottom = height; }
}
