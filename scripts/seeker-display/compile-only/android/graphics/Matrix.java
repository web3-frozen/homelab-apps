package android.graphics;
public class Matrix {
    public float translation;
    public Matrix() {}
    public Matrix(Matrix other) { translation = other.translation; }
    public boolean equals(Object other) { return other instanceof Matrix m && translation == m.translation; }
    public int hashCode() { return Float.hashCode(translation); }
}
