package android.graphics;
public final class Rect {
    public int left, top, right, bottom;
    public boolean isEmpty() { return right <= left || bottom <= top; }
    public String flattenToString() { return left + " " + top + " " + right + " " + bottom; }
}
