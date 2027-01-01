package android.os;
import java.util.HashMap;
import java.util.Map;
public final class ServiceManager {
    public static final Map<String, IBinder> services = new HashMap<>();
    public static IBinder getService(String name) { return services.get(name); }
}
