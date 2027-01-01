package android.app;
public final class ActivityManager {
    public static int user;
    public static int permission;
    public static int checkUidPermission(String name, int uid) {
        assert name.equals("android.permission.ACCESS_SURFACE_FLINGER") && uid == 2000;
        return permission;
    }
    public static int getCurrentUser() { return user; }
}
