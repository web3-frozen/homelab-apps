package android.content.pm;
public class ApplicationInfo {
    public static final int FLAG_SYSTEM = 1, FLAG_DEBUGGABLE = 2, FLAG_UPDATED_SYSTEM_APP = 1<<7,
            FLAG_TEST_ONLY = 1<<8, FLAG_INSTALLED = 1<<23, FLAG_IS_GAME = 1<<25, FLAG_SUSPENDED = 1<<30;
    public static final int CATEGORY_GAME = 0;
    public int flags, uid, category;
    public boolean enabled;
    public String packageName;
}
