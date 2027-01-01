package android.hardware;
public class HardwareBuffer implements AutoCloseable {
    public static final int RGBA_8888 = 1, RGBX_8888 = 2, RGB_565 = 4;
    public static final long USAGE_PROTECTED_CONTENT = 1 << 14;
    public int width, height, format = RGBA_8888;
    public long usage;
    public boolean lostAlpha, droppedOnCopy;
    public int transparentPixel = -1, alpha = 254, scaled, rows;
    public int getWidth() { return width; }
    public int getHeight() { return height; }
    public int getFormat() { return format; }
    public long getUsage() { return usage; }
    public boolean closed;
    public void close() { closed = true; }
}
