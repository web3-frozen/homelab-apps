package android.view.accessibility;
import android.graphics.Rect;
import java.util.ArrayList;
import java.util.List;
public class AccessibilityNodeInfo {
    public static final class AccessibilityAction {
        public int id;
        public CharSequence label;
        public AccessibilityAction(int id, String label) { this.id = id; this.label = label; }
        public int getId() { return id; }
        public CharSequence getLabel() { return label; }
    }
    public static final class CollectionItemInfo {
        public String column, row;
        public String getColumnTitle() { return column; }
        public String getRowTitle() { return row; }
    }
    public static final class RangeInfo {
        public float current;
        public float getCurrent() { return current; }
    }
    public CollectionItemInfo item;
    public RangeInfo range;
    public int checked;
    public String state, error, pane, container, tooltip, description;
    public List<AccessibilityAction> actions = new ArrayList<>();
    public List<AccessibilityAction> getActionList() { return actions; }
    public CharSequence getPaneTitle() { return pane; }
    public CharSequence getContainerTitle() { return container; }
    public CharSequence getTooltipText() { return tooltip; }
    public CharSequence getStateDescription() { return state; }
    public CharSequence getSupplementalDescription() { return description; }
    public CharSequence getError() { return error; }
    public CollectionItemInfo getCollectionItemInfo() { return item; }
    public RangeInfo getRangeInfo() { return range; }
    public String getUniqueId() { return null; }
    public int getChecked() { return checked; }
    public boolean isCheckable() { return true; }
    public boolean isTextEntryKey() { return false; }
    public boolean isLongClickable() { return false; }
    public boolean isScrollable() { return false; }
    public boolean isContentInvalid() { return false; }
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
