package android.graphics;
public class Matrix {
    public float translation;
    public void getValues(float[] values) {
        values[0] = values[4] = values[8] = 1;
        values[2] = translation;
    }
}
