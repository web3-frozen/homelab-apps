package android.content.pm;
public class InstallSourceInfo {
    public String installer, initiator;
    public int source;
    public String getInstallingPackageName() { return installer; }
    public String getInitiatingPackageName() { return initiator; }
    public int getPackageSource() { return source; }
}
