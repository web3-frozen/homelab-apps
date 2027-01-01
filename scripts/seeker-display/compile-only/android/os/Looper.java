package android.os;
public final class Looper {
    private static Looper main;
    public static Looper getMainLooper() { return main; }
    public static void prepareMainLooper() { assert main == null; main = new Looper(); }
}
