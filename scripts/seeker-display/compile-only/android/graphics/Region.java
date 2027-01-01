package android.graphics;
public class Region {
    public int inset;
    public Region() {}
    public Region(Region other) { inset = other.inset; }
    public boolean equals(Object other) { return other instanceof Region r && inset == r.inset; }
    public int hashCode() { return inset; }
}
