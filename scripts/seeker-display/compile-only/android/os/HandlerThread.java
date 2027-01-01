package android.os;
public class HandlerThread extends Thread {
    public static boolean running;
    public HandlerThread(String name) { super(name); }
    public void start() { assert !running; running = true; }
    public Looper getLooper() { assert running; return new Looper(); }
    public boolean quitSafely() { assert running; running = false; return true; }
}
