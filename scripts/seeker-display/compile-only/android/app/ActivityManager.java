package android.app;
public final class ActivityManager {
    public static final int START_SUCCESS = 0, START_TASK_TO_FRONT = 2, START_DELIVERED_TO_TOP = 3;
    public static int user;
    public static int permission;
    public static int checkUidPermission(String name, int uid) {
        assert name.equals("android.permission.ACCESS_SURFACE_FLINGER") && uid == 2000;
        return permission;
    }
    public static int getCurrentUser() { return user; }
}
