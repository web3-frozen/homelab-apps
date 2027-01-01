package android.graphics;
import android.hardware.HardwareBuffer;
import java.io.OutputStream;
public final class Bitmap {
    public enum Config { ARGB_8888 }
    public enum CompressFormat { PNG }
    public static int width, height;
    public static Bitmap wrapHardwareBuffer(HardwareBuffer buffer, ColorSpace space) {
        assert buffer != null && !buffer.closed;
        return new Bitmap();
    }
    public Bitmap copy(Config config, boolean mutable) {
        assert config == Config.ARGB_8888 && !mutable;
        return new Bitmap();
    }
    public static Bitmap createScaledBitmap(Bitmap image, int w, int h, boolean filter) {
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
