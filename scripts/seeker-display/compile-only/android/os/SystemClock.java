package android.os;
public final class SystemClock {
    public static long elapsed;
    public static long elapsedRealtime() { return elapsed; }
    public static long uptimeMillis() { return 800L; }
}
