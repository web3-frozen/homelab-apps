package android.content;
public class Intent {
    public static final String ACTION_MAIN = "android.intent.action.MAIN";
    public static final String CATEGORY_LAUNCHER = "android.intent.category.LAUNCHER";
    public static final int FLAG_ACTIVITY_NEW_TASK = 0x10000000;
    public final String action;
    public String category, target;
    public ComponentName component;
    public int flags;
    public Intent(String action) { this.action = action; }
    public Intent addCategory(String value) { category = value; return this; }
    public Intent setPackage(String value) { target = value; return this; }
    public Intent setComponent(ComponentName value) { component = value; return this; }
    public Intent addFlags(int value) { flags |= value; return this; }
}
