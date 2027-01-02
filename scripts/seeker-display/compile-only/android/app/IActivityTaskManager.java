package android.app;
public interface IActivityTaskManager {
    ActivityTaskManager.RootTaskInfo getFocusedRootTaskInfo();
    default int startActivityAsUser(IApplicationThread caller, String callingPackage,
            String callingFeatureId, android.content.Intent intent, String resolvedType,
            android.os.IBinder resultTo, String resultWho, int requestCode, int flags,
            ProfilerInfo profilerInfo, android.os.Bundle options, int userId) {
        throw new AssertionError("Unexpected launch");
    }
    default android.window.TaskSnapshot takeTaskSnapshot(int id, boolean update) {
        throw new AssertionError("Unexpected capture");
    }
}
