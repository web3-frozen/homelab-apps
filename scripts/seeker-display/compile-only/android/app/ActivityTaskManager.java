package android.app;
public final class ActivityTaskManager {
    public static IActivityTaskManager service;
    public static IActivityTaskManager getService() { return service; }
    public static class RootTaskInfo extends TaskInfo {}
}
