package android.view;
public class KeyEvent extends InputEvent {
    public static final int ACTION_DOWN = 0, ACTION_UP = 1;
    public static final int KEYCODE_BACK = 4;
    public static final int FLAG_CANCELED = 0x20;
    public long down, time;
    public int action, code, repeat, meta, device, scancode, flags, source, display = -1;
    public KeyEvent(long downTime, long eventTime, int action, int code, int repeat,
            int metaState, int deviceId, int scancode, int flags, int source) {
        this.down = downTime;
        this.time = eventTime;
        this.action = action;
        this.code = code;
        this.repeat = repeat;
        this.meta = metaState;
        this.device = deviceId;
        this.scancode = scancode;
        this.flags = flags;
        this.source = source;
    }
    public final void setDisplayId(int displayId) { this.display = displayId; }
}
