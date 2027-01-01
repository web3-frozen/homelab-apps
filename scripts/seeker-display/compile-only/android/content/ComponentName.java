package android.content;
public final class ComponentName {
    private final String app, activity;
    public ComponentName(String app, String activity) {
        this.app = app;
        this.activity = activity;
    }
    public String getPackageName() { return app; }
    public String getClassName() { return activity; }
}
