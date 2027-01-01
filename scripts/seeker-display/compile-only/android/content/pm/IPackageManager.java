package android.content.pm;
import android.content.Intent;
import android.os.IBinder;
public interface IPackageManager {
    ParceledListSlice<ResolveInfo> queryIntentActivities(Intent intent, String type, long flags, int user);
    PackageInfo getPackageInfo(String packageName, long flags, int user);
    InstallSourceInfo getInstallSourceInfo(String packageName, int user);
    abstract class Stub {
        public static IPackageManager asInterface(IBinder binder) { return (IPackageManager) binder; }
    }
}
