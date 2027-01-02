package android.content.pm;
import android.content.Intent;
import android.os.IBinder;
public interface IPackageManager {
    ParceledListSlice<ResolveInfo> queryIntentActivities(Intent intent, String type, long flags, int user);
    default ResolveInfo resolveIntent(Intent intent, String type, long flags, int user) {
        throw new AssertionError("Unexpected launcher lookup");
    }
    PackageInfo getPackageInfo(String packageName, long flags, int user);
    InstallSourceInfo getInstallSourceInfo(String packageName, int user);
    default String[] getPackagesForUid(int uid) { throw new AssertionError("Unexpected UID lookup"); }
    abstract class Stub {
        public static IPackageManager asInterface(IBinder binder) { return (IPackageManager) binder; }
    }
}
