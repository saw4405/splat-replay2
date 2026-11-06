package app.splatreplay.android;

/** PCの到達性と画面の読み込みを別々に管理する。 */
public final class ConnectionState {
    private int failures;
    private boolean loading;
    private boolean ready;
    private boolean reloadRequired = true;

    /** 成功時だけ、重複しない画面読み込みを要求する。 */
    public boolean checked(boolean reachable) {
        if (!reachable) {
            failures = Math.min(failures + 1, 3);
            if (failures >= 3) reloadRequired = true;
            return false;
        }
        failures = 0;
        if (loading || !reloadRequired) return false;
        loading = true;
        ready = false;
        reloadRequired = false;
        return true;
    }

    public void pageReady() { loading = false; ready = true; }
    public void pageFailed() { loading = false; ready = false; reloadRequired = true; }
    public boolean isReady() { return ready; }
    public boolean isLoading() { return loading; }
    public boolean isUnavailable() { return failures >= 3; }
    public boolean isChecking() { return failures > 0 || !ready; }
}
