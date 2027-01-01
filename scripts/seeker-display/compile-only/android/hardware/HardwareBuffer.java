package android.hardware;
public class HardwareBuffer implements AutoCloseable {
    public boolean closed;
    public void close() { closed = true; }
}
