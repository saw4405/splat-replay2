"""進捗の履歴。件数が増えても、接続中の画面と開き直した画面に届くことを守る。"""

from __future__ import annotations

from splat_replay.application.services.common.progress import (
    ProgressEventStore,
)


def _percent(value: float) -> dict[str, object]:
    return {
        "kind": "item_stage",
        "task_id": "auto_edit",
        "item_index": 0,
        "item_key": "concat",
        "progress_percent": value,
    }


def test_new_events_keep_arriving_after_the_limit() -> None:
    store = ProgressEventStore(max_events=500)
    store.record_payload({"kind": "start", "task_id": "auto_edit"})
    _, cursor = store.read_since(0)
    for i in range(600):
        store.record_payload(_percent(i / 10))
        events, cursor = store.read_since(cursor)
        assert [e["progress_percent"] for e in events] == [i / 10]

    store.record_payload({"kind": "finish", "task_id": "auto_edit"})
    events, _ = store.read_since(cursor)

    assert [e["kind"] for e in events] == ["finish"]
    replayed, _ = store.read_since(0)
    assert replayed[0]["kind"] == "start"
    assert len(replayed) == 500
