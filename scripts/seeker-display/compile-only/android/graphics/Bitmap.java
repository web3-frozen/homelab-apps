package android.graphics;
import android.hardware.HardwareBuffer;
import java.io.OutputStream;
public final class Bitmap {
    public enum Config { ARGB_8888 }
    public enum CompressFormat { PNG }
    public static int width, height;
    public static int copyRedactedFrom, copyRedactedTo;
    public static int previewRedactedFrom, previewRedactedTo;
    public static boolean previewImmutable;
    private HardwareBuffer buffer;
    private boolean software, mutable, isPreview;
    private int bmpWidth, bmpHeight;
    public static void resetTracking() {
        copyRedactedFrom = copyRedactedTo = -1;
        previewRedactedFrom = previewRedactedTo = -1;
        previewImmutable = false;
    }
    public Config getConfig() { assert software; return Config.ARGB_8888; }
    public int getWidth() { return buffer != null ? buffer.width : bmpWidth; }
    public int getHeight() { return buffer != null ? buffer.height : bmpHeight; }
    public boolean isMutable() { return mutable; }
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
    public void setPixels(int[] pixels, int offset, int stride, int x, int y, int w, int h) {
        assert mutable && x == 0 && h == 1 && stride == w && offset == 0 && pixels.length == w;
        assert w == getWidth() && y >= 0 && y < getHeight();
        for (int color : pixels) assert color == 0xff000000;
        if (isPreview) {
            if (previewRedactedFrom == -1) previewRedactedFrom = y;
            else assert y == previewRedactedTo + 1;
            previewRedactedTo = y;
        } else {
            assert software && !buffer.closed && buffer.rows == buffer.height;
            if (copyRedactedFrom == -1) copyRedactedFrom = y;
            else assert y == copyRedactedTo + 1;
            copyRedactedTo = y;
        }
    }
    public static Bitmap wrapHardwareBuffer(HardwareBuffer buffer, ColorSpace space) {
        assert buffer != null && !buffer.closed;
        Bitmap hardware = new Bitmap();
        hardware.buffer = buffer;
        buffer.rows = 0;
        copyRedactedFrom = copyRedactedTo = -1;
        previewRedactedFrom = previewRedactedTo = -1;
        return hardware;
    }
    public Bitmap copy(Config config, boolean isMutable) {
        assert config == Config.ARGB_8888 && isMutable;
        Bitmap copy = new Bitmap();
        copy.software = true;
        copy.mutable = isMutable;
        copy.buffer = buffer;
        copy.isPreview = isPreview;
        copy.bmpWidth = bmpWidth;
        copy.bmpHeight = bmpHeight;
        return copy;
    }
    public static Bitmap createScaledBitmap(Bitmap image, int w, int h, boolean filter) {
        assert image.software && image.buffer.rows == image.buffer.height;
        image.buffer.scaled++;
        width = w;
        height = h;
        Bitmap preview = new Bitmap();
        preview.software = true;
        preview.isPreview = true;
        preview.mutable = !previewImmutable;
        preview.bmpWidth = w;
        preview.bmpHeight = h;
        return preview;
    }
    public boolean compress(CompressFormat format, int quality, OutputStream out) throws Exception {
        assert format == CompressFormat.PNG;
        out.write(new byte[]{80, 78, 71});
        return true;
    }
}
