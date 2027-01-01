package android.graphics;
import android.hardware.HardwareBuffer;
import java.io.OutputStream;
public final class Bitmap {
    public enum Config { ARGB_8888 }
    public enum CompressFormat { PNG }
    public static int width, height;
    private HardwareBuffer buffer;
    private boolean software;
    public Config getConfig() { assert software; return Config.ARGB_8888; }
    public int getWidth() { return buffer.width; }
    public int getHeight() { return buffer.height; }
    public boolean hasAlpha() {
        return buffer.format == HardwareBuffer.RGBA_8888 && !buffer.lostAlpha
                && !(software && buffer.droppedOnCopy);
    }
    public void getPixels(int[] pixels, int offset, int stride, int x, int y, int w, int h) {
        assert software && !buffer.closed && w == buffer.width && x == 0 && h == 1;
        assert stride == w && offset == 0 && pixels.length == w && y == buffer.rows;
        buffer.rows++;
        java.util.Arrays.fill(pixels, 0xff123456);
        int index = buffer.transparentPixel - y * w;
        if (index >= 0 && index < w) pixels[index] = (buffer.alpha << 24) | 0x123456;
    }
    public static Bitmap wrapHardwareBuffer(HardwareBuffer buffer, ColorSpace space) {
        assert buffer != null && !buffer.closed;
        Bitmap hardware = new Bitmap();
        hardware.buffer = buffer;
        buffer.rows = 0;
        return hardware;
    }
    public Bitmap copy(Config config, boolean mutable) {
        assert config == Config.ARGB_8888 && !mutable;
        Bitmap copy = new Bitmap();
        copy.software = true;
        copy.buffer = buffer;
        return copy;
    }
    public static Bitmap createScaledBitmap(Bitmap image, int w, int h, boolean filter) {
        assert image.software && image.buffer.rows == image.buffer.height;
        image.buffer.scaled++;
        width = w;
        height = h;
        return new Bitmap();
    }
    public boolean compress(CompressFormat format, int quality, OutputStream out) throws Exception {
        assert format == CompressFormat.PNG;
        out.write(new byte[]{80, 78, 71});
        return true;
    }
}
