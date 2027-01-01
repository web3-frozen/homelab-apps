package android.os;

import android.app.UiAutomation;

// Service-side delivery can be pending on the local callback looper until
// after a metadata query returns. Run queued callbacks on a separate thread.
public final class Handler {
    public static boolean blocked, reject;
    public static Runnable pending;
    public static Looper observer;
    private final Looper looper;

    public Handler(Looper looper) { this.looper = looper; }

    public static void reset() {
        blocked = reject = false;
        pending = null;
        observer = null;
    }

    public boolean postDelayed(Runnable message, long delay) {
        assert looper == observer && UiAutomation.connected && UiAutomation.listener != null;
        assert delay == 0 || delay == 75;
        if (reject) return false;
        if (blocked) return true;
        Runnable event = pending;
        pending = null;
        if (event == null) message.run();
        else new Thread(() -> {
            event.run();
            message.run();
        }).start();
        return true;
    }
}
