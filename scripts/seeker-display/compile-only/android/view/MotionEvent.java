package android.view;
public final class MotionEvent extends InputEvent {
    public static final int ACTION_DOWN = 0, ACTION_UP = 1, ACTION_MOVE = 2, ACTION_CANCEL = 3;
    public long down, time;
    public int action, source, display;
    public float x, y;
    public boolean recycled;
    public static MotionEvent obtain(long down, long now, int action, float x, float y,
            float pressure, float size, int metaState, float xp, float yp, int device,
            int edges, int source, int display) {
        MotionEvent event = new MotionEvent();
        event.down = down;
        event.time = now;
        event.action = action;
        event.source = source;
        event.display = display;
        event.x = x;
        event.y = y;
        return event;
    }
    public void recycle() { recycled = true; }
}
