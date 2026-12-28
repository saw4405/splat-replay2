"""演出を付けられない試合があっても、編集と元録画を守る判断。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import cast
from unittest.mock import MagicMock

import pytest

from splat_replay.application.interfaces.match_decoration import (
    DrawnThumbnail,
    Lineup,
    LineupMatch,
    MatchDecorationError,
    MatchOutcome,
    MatchPast,
    SpokenHistory,
    ThumbnailRequest,
)
from splat_replay.application.services.editing.decoration_board import (
    DecorationBoard,
)
from splat_replay.application.services.editing.match_decoration import (
    DecoratedGroup,
    MatchDecorationService,
)
from splat_replay.application.interfaces.history import BattleHistoryEntry
from splat_replay.domain.models import (
    BattleResult,
    Judgement,
    Match,
    RecordingMetadata,
    Rule,
    Stage,
    VideoAsset,
)
from splat_replay.domain.models.match_story import (
    MatchRecord,
    Standing,
    Tally,
)


class _Decorator:
    """試合名ごとに成否を決められる、作業場所つきの代役。"""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.free = 10**12
        self.shrinks_to: int | None = None  # 1試合描いた後の空き
        self.unreadable: set[str] = set()
        self.can_reencode = True
        self.history: SpokenHistory = {}
        self.past: dict[str, list[str]] = {}
        self.recent: dict[str, tuple[Tally, ...]] = {}
        self.standing: dict[str, Standing | None] = {}
        self.designs: dict[str, str] = {}
        self.can_draw = True
        self.requests: list[ThumbnailRequest] = []
        self.opened: list[str] = []  # 予告を付けた試合
        self.lineups: list[Lineup | None] = []

    def is_available(self) -> bool:
        return True

    def prepare_workspace(self) -> Path:
        self.clear_workspace()
        self.workspace.mkdir(parents=True)
        return self.workspace

    def clear_workspace(self) -> None:
        for path in self.workspace.glob("*"):
            path.unlink()
        if self.workspace.exists():
            self.workspace.rmdir()

    def free_space(self) -> int:
        return self.free

    def size_of(self, video: Path) -> int:
        return 1_000_000_000

    def match_key(self, asset: VideoAsset) -> str:
        return asset.video.stem

    async def decorate(
        self,
        asset: VideoAsset,
        output: Path,
        past: MatchPast,
        cancel_event: Event,
        *,
        opening: bool = False,
        shots: int = 0,
        lineup: Lineup | None = None,
    ) -> MatchOutcome:
        _ = cancel_event, shots
        self.lineups.append(lineup)
        name = asset.video.stem
        self.past[name] = list(past.lines)
        self.recent[name] = past.recent
        self.standing[name] = past.standing
        if opening:
            self.opened.append(name)
        if name in self.unreadable:
            raise MatchDecorationError("時計を読めません")
        output.write_text(f"演出:{name}", encoding="utf-8")
        self.free = self.shrinks_to or self.free
        return MatchOutcome((f"{name}の句",))

    async def reencode(
        self, asset: VideoAsset, output: Path, cancel_event: Event
    ) -> None:
        _ = cancel_event
        if not self.can_reencode:
            raise MatchDecorationError("書き出せません")
        output.write_text(f"素:{asset.video.stem}", encoding="utf-8")

    def load_history(self) -> SpokenHistory:
        return dict(self.history)

    def save_history(self, history: SpokenHistory) -> None:
        self.history = history

    async def draw_thumbnail(
        self, request: ThumbnailRequest, cancel_event: Event
    ) -> DrawnThumbnail:
        _ = cancel_event
        self.requests.append(request)
        if not self.can_draw:
            raise MatchDecorationError("案がありません")
        return DrawnThumbnail(b"png", "eye")

    def load_designs(self) -> dict[str, str]:
        return dict(self.designs)

    def save_designs(self, designs: dict[str, str]) -> None:
        self.designs = designs

    def load_records(self) -> list[MatchRecord]:
        return []

    def save_records(self, records: Sequence[MatchRecord]) -> None:
        _ = records


VIDEOS = [Path(f"/rec/{name}.mkv") for name in ("a", "b", "c")]


async def _run(
    decorator: _Decorator, seen: list[int] | None = None
) -> tuple[MatchDecorationService, DecoratedGroup]:
    service = MatchDecorationService(decorator, MagicMock())
    result = await service.decorate_group(
        [VideoAsset(video) for video in VIDEOS],
        (seen if seen is not None else []).append,
        Event(),
    )
    return service, result


@pytest.mark.asyncio
async def test_all_matches_are_replaced_by_decorated_videos(
    tmp_path: Path,
) -> None:
    seen: list[int] = []
    decorator = _Decorator(tmp_path / "work")

    _, result = await _run(decorator, seen)

    assert [result.source_of(v).read_text() for v in VIDEOS] == [
        "演出:a",
        "演出:b",
        "演出:c",
    ]
    assert result.undecorated == ()
    assert seen == [0, 1, 2]
    # 冒頭の予告は、つないだ動画の先頭にだけ付く
    assert decorator.opened == ["a"]


@pytest.mark.asyncio
async def test_unreadable_match_is_reencoded_to_join_with_the_others(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.unreadable = {"b"}

    _, result = await _run(decorator)

    assert [result.source_of(v).read_text() for v in VIDEOS] == [
        "演出:a",
        "素:b",
        "演出:c",
    ]
    assert result.undecorated == (VIDEOS[1],)


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["容量不足", "全試合", "形式"])
async def test_group_falls_back_to_the_original_recordings(
    tmp_path: Path, cause: str
) -> None:
    decorator = _Decorator(tmp_path / "work")
    if cause == "容量不足":
        decorator.free = 2_000_000_000
    elif cause == "全試合":
        decorator.unreadable = {"a", "b", "c"}
    else:
        decorator.unreadable = {"b"}
        decorator.can_reencode = False

    _, result = await _run(decorator)

    assert [result.source_of(v) for v in VIDEOS] == VIDEOS
    assert result.undecorated == tuple(VIDEOS)
    assert not list((tmp_path / "work").glob("*"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("joins_in_place", "decorated"), [(True, True), (False, False)]
)
async def test_needed_space_depends_on_how_the_group_is_joined(
    tmp_path: Path, joins_in_place: bool, decorated: bool
) -> None:
    decorator = _Decorator(tmp_path / "work")
    # 1GBの試合が3つ。消しながらつなぐなら6.2GB、そうでなければ8.8GB要る
    decorator.free = 6_500_000_000

    result = await MatchDecorationService(
        decorator, MagicMock()
    ).decorate_group(
        [VideoAsset(video) for video in VIDEOS],
        lambda _index: None,
        Event(),
        joins_in_place=joins_in_place,
    )

    assert bool(result.sources) is decorated


@pytest.mark.asyncio
async def test_group_is_not_decorated_when_space_runs_out_while_drawing(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.shrinks_to = 1_500_000_000

    _, result = await _run(decorator)

    assert result.undecorated == tuple(VIDEOS)
    assert not list((tmp_path / "work").glob("*"))


@pytest.mark.asyncio
async def test_lines_are_remembered_only_after_the_edit_is_committed(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.history = {"古い試合": ("昔の句",), "b": ("前回のbの句",)}

    service, result = await _run(decorator)

    # b をやり直すときは、b より前の試合の句だけを見る
    assert decorator.past["b"] == ["昔の句"]
    assert "a" not in decorator.history

    await service.remember(result)

    assert decorator.history["a"] == ("aの句",)
    assert decorator.history["b"] == ("bの句",)


def _battle(
    minute: int, kill: int, rule: Rule | None = Rule.TOWER_CONTROL
) -> RecordingMetadata:
    return RecordingMetadata(
        started_at=datetime(2026, 12, 16, 21, minute),
        judgement=Judgement.WIN,
        result=BattleResult(Match.X, rule, Stage.UMAMI_RUINS, kill, 0, 0),
    )


@pytest.mark.asyncio
async def test_session_thumbnail_uses_only_known_facts_and_is_remembered(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.designs = {"前の動画": "gift"}
    battles = MagicMock()
    # 21:20 の試合は、ルールを読めていない
    battles.list_all.return_value = [
        BattleHistoryEntry(str(m.started_at), m)
        for m in (_battle(0, 5), _battle(10, 7), _battle(20, 9, None))
    ]
    service = MatchDecorationService(decorator, MagicMock(), battles)
    group = [
        VideoAsset(VIDEOS[0], metadata=_battle(10, 7)),
        VideoAsset(VIDEOS[1], metadata=_battle(30, 8)),
    ]

    result = await service.decorate_group(group, lambda _index: None, Event())
    await service.remember(result)

    assert decorator.recent["a"] == (Tally(5, 0, 0),)
    request = decorator.requests[0]
    assert [m.follows_gap for m in request.session.matches] == [False, True]
    assert request.used == ("gift",)
    assert result.thumbnail == DrawnThumbnail(b"png", "eye")
    assert decorator.designs == {"前の動画": "gift", "a-bx2": "eye"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("history", "expected"),
    [
        ([], None),  # 履歴が読めないときに「初めて」とは言わない
        ([("WIN", 40)], (0, 0)),  # この試合より後
        ([("WIN", 0), ("LOSE", 5), ("WIN", 10), (None, 15)], (2, 1)),
        ([(None, 0)], None),
    ],
)
async def test_standing_counts_only_earlier_matches_of_the_same_kind(
    tmp_path: Path,
    history: list[tuple[str | None, int]],
    expected: tuple[int, int] | None,
) -> None:
    decorator, battles = _Decorator(tmp_path / "work"), MagicMock()
    rows = [
        replace(_battle(minute, 5), judgement=Judgement[won] if won else None)
        for won, minute in history
    ]
    # ルールが違う試合は数えない
    rows += [_battle(1, 5, Rule.RAINMAKER)] if history else []
    battles.list_all.return_value = [
        BattleHistoryEntry(str(m.started_at), m) for m in rows
    ]

    await MatchDecorationService(
        decorator, MagicMock(), battles
    ).decorate_group(
        [VideoAsset(VIDEOS[0], metadata=_battle(30, 8))],
        lambda _index: None,
        Event(),
    )

    assert decorator.standing["a"] == (
        Standing("ナンプラー遺跡", "ガチヤグラ", *expected)
        if expected
        else None
    )


@pytest.mark.asyncio
async def test_every_match_knows_the_whole_lineup_unless_it_is_alone(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    lost = replace(_battle(30, 8), judgement=Judgement.LOSE)
    group = [
        VideoAsset(VIDEOS[0], metadata=_battle(10, 7)),
        VideoAsset(VIDEOS[1], metadata=lost),
        VideoAsset(VIDEOS[2]),
    ]
    service = MatchDecorationService(decorator, MagicMock())

    await service.decorate_group(group, lambda _index: None, Event())
    await service.decorate_group(group[:1], lambda _index: None, Event())

    matches = tuple(
        LineupMatch(video, won)
        for video, won in zip(VIDEOS, (True, False, None), strict=True)
    )
    assert decorator.lineups == [*(Lineup(i, matches) for i in range(3)), None]


@pytest.mark.asyncio
async def test_videos_stay_decorated_when_the_thumbnail_cannot_be_drawn(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.can_draw = False
    group = [VideoAsset(VIDEOS[0], metadata=_battle(10, 7))]

    result = await MatchDecorationService(
        decorator, MagicMock()
    ).decorate_group(group, lambda _index: None, Event())

    assert result.thumbnail is None
    assert result.source_of(VIDEOS[0]).read_text() == "演出:a"


@pytest.mark.asyncio
async def test_screen_status_marks_failed_matches_and_is_cleared(
    tmp_path: Path,
) -> None:
    decorator = _Decorator(tmp_path / "work")
    decorator.unreadable = {"b"}
    board = DecorationBoard()
    service = MatchDecorationService(decorator, MagicMock(), board=board)

    await service.decorate_group(
        [VideoAsset(video) for video in VIDEOS], lambda _: None, Event()
    )

    matches = cast(list[dict[str, object]], board.view()["matches"])
    assert [m["status"] for m in matches] == ["done", "failed", "done"]
    assert board.view()["stage"] == "thumbnail"
    await service.discard()
    assert board.view() == {"active": False}
