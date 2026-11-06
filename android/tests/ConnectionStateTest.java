import app.splatreplay.android.ConnectionState;

/** 通信の瞬断・読込遅延・継続切断からの復旧を守る回帰テスト。 */
public final class ConnectionStateTest {
    public static void main(String[] args) {
        ConnectionState state = new ConnectionState();
        assert state.checked(true);
        assert !state.isReady() : "health成功だけで接続済にしない";
        assert !state.checked(true) : "読込中に再読込しない";
        state.pageReady();
        assert !state.checked(false);
        assert state.isReady() && !state.isUnavailable() : "一時的失敗で画面を消さない";
        assert !state.checked(true) : "瞬断からの回復では再読込しない";
        state.checked(false); state.checked(false); state.checked(false);
        assert state.isUnavailable();
        assert state.checked(true) : "継続切断後は更新されたPC画面を読み直す";
        assert !state.checked(true) : "復旧読み込みも単一実行";
        state.pageFailed();
        assert state.checked(true) : "主文書の失敗は自動再試行する";
        state.pageReady();
        assert state.isReady() && !state.isChecking();
        ConnectionState slow = new ConnectionState();
        assert slow.checked(true);
        slow.checked(false);
        assert !slow.checked(true) : "遅い初回読込をhealthの復旧で中断しない";
        slow.pageFailed();
        assert !slow.checked(false) : "接続不能中は失敗した文書を再読込しない";
        assert slow.checked(true);
        slow.pageReady();
        assert slow.isReady();
        ConnectionState interrupted = new ConnectionState();
        assert interrupted.checked(true);
        interrupted.checked(false); interrupted.checked(false); interrupted.checked(false);
        assert interrupted.isUnavailable() && interrupted.isLoading();
        // Activityは非表示にする前に読込を中断し、失敗へ遷移させる。
        interrupted.pageFailed();
        assert interrupted.checked(true) : "読込中の継続切断から即座に再試行できる";
        System.out.println("Connection state checks passed");
    }
}
