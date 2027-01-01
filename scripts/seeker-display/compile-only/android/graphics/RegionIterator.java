package android.graphics;
public final class RegionIterator {
    private final Region region;
    private int index;
    public RegionIterator(Region region) { this.region = region; }
    public boolean next(Rect part) {
        if (index >= region.rectangles) return false;
        part.left = index == region.rectangles - 1 ? region.inset : 0;
        part.right = 1200;
        part.top = index * 2;
        part.bottom = part.top + 1;
        index++;
        return true;
    }
}
