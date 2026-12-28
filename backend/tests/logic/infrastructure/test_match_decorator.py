"""演出の作業プロセスとの受け渡し。録画中の待機・中止・失敗を守る。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock

import psutil
import pytest

from splat_replay.application.interfaces.match_decoration import (
    DrawnThumbnail,
    MatchDecorationError,
    MatchOutcome,
    MatchPast,
    ThumbnailRequest,
)
from splat_replay.domain.models import (
    BattleResult,
    Match,
    RecordingMetadata,
    Rule,
    Stage,
    VideoAsset,
)
from splat_replay.domain.models.match_story import MatchRecord, Tally
from splat_replay.domain.services.session_thumbnail import (
    Session,
    SessionMatch,
)
from splat_replay.infrastructure.adapters.decoration import decorator
from splat_replay.infrastructure.adapters.decoration.decorator import (
    SubprocessMatchDecorator,
)

# 作業プロセスの代役。待機の合図を見ながら、出力と結果を書く
_WORKER = """
import json, os, subprocess, sys, time
from pathlib import Path

root = Path(sys.argv[1])
if (root / "thumbnail.json").exists():
    job = json.loads((root / "thumbnail.json").read_text(encoding="utf-8"))
    Path(job["output"]).write_bytes(b"png")
    empty = {"lines": [], "record": None}
    result = {"result": empty, "design": job["used"][-1], "error": None}
    (root / "result.json").write_text(json.dumps(result), encoding="utf-8")
    sys.exit()
job = json.loads((root / "job.json").read_text(encoding="utf-8"))
mode = Path(job["source"]).stem.split("_")[-1]
output = Path(job["output"])
if mode == "crash":
    output.write_text("途中")
    sys.exit("壊れました")
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    (output.parent / "pids").write_text(f"{os.getpid()} {child.pid}")
    time.sleep(60)
paused = (root / "pause").exists()
while (root / "pause").exists():
    time.sleep(0.02)
output.write_text("待った" if paused else "すぐ")
if job["previews"]:
    # 終わる直前に書いた状態
    status = {"phase": "finishing", "done": 3, "total": 3, "frames": [],
              "cards": [], "steps": 0}
    (root / "status.json").write_text(json.dumps(status), encoding="utf-8")
record = job["past"]["records"][0] if job["past"]["records"] else None
lines = [job["rule"], *job["past"]["lines"]]
result = {
    "result": {"lines": lines, "record": record},
    "design": None,
    "error": None,
}
(root / "result.part").write_text(json.dumps(result), encoding="utf-8")
os.replace(root / "result.part", root / "result.json")
"""


PAST = MatchPast(
    ("前の句",),
    (Tally(10, 3, 2),),
    (MatchRecord("20261216_210000", "news", None, 61.5),),
)


class _Recording:
    def __init__(self) -> None:
        self.active = False

    def __call__(self) -> bool:
        return self.active


@pytest.fixture
def recording() -> _Recording:
    return _Recording()


@pytest.fixture
def subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recording: _Recording
) -> SubprocessMatchDecorator:
    script = tmp_path / "worker.py"
    script.write_text(_WORKER, encoding="utf-8")
    monkeypatch.setattr(decorator, "worker_entry", lambda: [str(script)])
    return SubprocessMatchDecorator(
        assets_root=tmp_path / "assets",
        weapons_dir=tmp_path / "weapons",
        workspace_root=tmp_path / "decorating",
        history_file=tmp_path / "config" / "history.json",
        records_file=tmp_path / "config" / "records.json",
        designs_file=tmp_path / "config" / "designs.json",
        icons_dir=tmp_path / "icons",
        is_recording=recording,
        logger=MagicMock(),
    )


def _asset(
    tmp_path: Path, mode: str, rule: Rule = Rule.RAINMAKER
) -> VideoAsset:
    metadata = RecordingMetadata(
        started_at=datetime(2026, 12, 16, 21, 34, 46),
        result=BattleResult(
            match=Match.X,
            rule=rule,
            stage=Stage.UMAMI_RUINS,
            kill=1,
            death=0,
            special=0,
        ),
    )
    video = tmp_path / f"20261216_213446_{mode}.mkv"
    video.write_bytes(b"recording")
    return VideoAsset(video, metadata=metadata)


@pytest.mark.asyncio
async def test_drawing_waits_while_recording(
    tmp_path: Path, subject: SubprocessMatchDecorator, recording: _Recording
) -> None:
    output = subject.prepare_workspace() / "000.mkv"
    recording.active = True
    task = asyncio.create_task(
        subject.decorate(_asset(tmp_path, "ok"), output, PAST, Event())
    )
    await asyncio.sleep(0.6)
    assert not task.done()

    recording.active = False

    outcome = await asyncio.wait_for(task, 20)
    assert outcome == MatchOutcome(("hoko", "前の句"), PAST.records[0])
    assert output.read_text() == "待った"


@pytest.mark.asyncio
async def test_cancel_stops_the_whole_process_family(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    workspace, cancel = subject.prepare_workspace(), Event()
    task = asyncio.create_task(
        subject.decorate(
            _asset(tmp_path, "hang"),
            workspace / "000.mkv",
            MatchPast(),
            cancel,
        )
    )
    async with asyncio.timeout(20):
        while not (workspace / "pids").exists():
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        cancel.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    for pid in (workspace / "pids").read_text().split():
        assert not psutil.pid_exists(int(pid))


@pytest.mark.asyncio
async def test_failures_leave_the_recording_and_no_partial_output(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    output = subject.prepare_workspace() / "000.mkv"
    crashed = _asset(tmp_path, "crash")

    with pytest.raises(MatchDecorationError):
        await subject.decorate(crashed, output, MatchPast(), Event())
    with pytest.raises(MatchDecorationError):
        await subject.decorate(
            _asset(tmp_path, "ok", Rule.TRICOLOR_TURF_WAR),
            output,
            MatchPast(),
            Event(),
        )

    assert crashed.video.read_bytes() == b"recording"
    assert not output.exists()


def test_leftovers_of_a_dead_run_are_removed(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    dead = tmp_path / "decorating" / "run-999999999"
    alive = tmp_path / "decorating" / "run-1"
    for folder in (dead, alive):
        folder.mkdir(parents=True)

    subject.prepare_workspace()

    assert not dead.exists()
    assert alive.exists()


def test_history_survives_a_broken_file(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    subject.save_history({"a": ("start_0", "win_1")})
    subject.save_records(PAST.records)
    subject.save_designs({"a-bx2": "eye"})
    assert subject.load_history() == {"a": ("start_0", "win_1")}
    assert subject.load_records() == list(PAST.records)
    assert subject.load_designs() == {"a-bx2": "eye"}

    for path in (tmp_path / "config").iterdir():
        path.write_text("{", encoding="utf-8")
    assert subject.load_history() == {}
    assert subject.load_records() == []
    assert subject.load_designs() == {}


@pytest.mark.asyncio
async def test_thumbnail_request_reaches_the_worker_and_comes_back(
    subject: SubprocessMatchDecorator,
) -> None:
    subject.prepare_workspace()
    request = ThumbnailRequest(
        Session((SessionMatch(True, 9, 2000),)),
        ("20261216_213446",),
        "Xマッチ",
        Rule.TURF_WAR,
        ("eye", "gift"),
    )

    drawn = await subject.draw_thumbnail(request, Event())

    assert drawn == DrawnThumbnail(b"png", "gift")


def test_assets_are_available_only_after_everything_is_written(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    assert not subject.is_available()

    manifest = tmp_path / "assets" / "manifest.json"
    manifest.parent.mkdir()
    # 前の版の一式には、今の演出に要る素材が足りない
    manifest.write_text(json.dumps({"version": 3}))
    assert not subject.is_available()

    manifest.write_text(json.dumps({"version": 4}))
    assert subject.is_available()


@pytest.mark.asyncio
async def test_last_status_is_relayed_and_a_broken_screen_does_not_fail(
    tmp_path: Path, subject: SubprocessMatchDecorator
) -> None:
    observer = MagicMock()
    observer.update.side_effect = RuntimeError("画面側の失敗")
    subject._observer = observer
    output = subject.prepare_workspace() / "000.mkv"

    await subject.decorate(_asset(tmp_path, "ok"), output, PAST, Event())

    assert output.exists()
    snapshot, images = observer.update.call_args.args
    assert (snapshot.phase, snapshot.done) == ("finishing", 3)
    assert images.name == "20261216_213446"
