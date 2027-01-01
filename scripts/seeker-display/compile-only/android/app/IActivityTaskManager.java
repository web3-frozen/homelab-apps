package android.app;
public interface IActivityTaskManager {
    ActivityTaskManager.RootTaskInfo getFocusedRootTaskInfo();
    default android.window.TaskSnapshot takeTaskSnapshot(int id, boolean update) {
        throw new AssertionError("Unexpected capture");
    }
}
