"""つなぐ前の試合に演出を付け、元録画との対応表を作る。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import Event

from splat_replay.application.interfaces import LoggerPort
from splat_replay.application.interfaces.match_decoration import (
    DrawnThumbnail,
    Lineup,
    LineupMatch,
    MatchDecorationError,
    MatchDecorator,
    MatchOutcome,
    MatchPast,
    SpokenHistory,
    ThumbnailRequest,
)
from splat_replay.application.interfaces.history import (
    BattleHistoryRepositoryPort,
)
from splat_replay.domain.models import VideoAsset
from splat_replay.domain.models.match_story import (
    MatchRecord,
    Standing,
    Tally,
)
from splat_replay.domain.models.judgement import Judgement
from splat_replay.domain.models.rate import XP
from splat_replay.domain.models.recording_metadata import RecordingMetadata
from splat_replay.domain.models.result import BattleResult
from splat_replay.domain.services.session_thumbnail import (
    Session,
    SessionMatch,
)

from .decoration_board import DecorationBoard

_SPACE_RATIO = 1.3  # 演出入りの大きさ。元録画に対する倍率の上限
_SPACE_MARGIN = 1_000_000_000
_SCENES = 30  # サムネイル用に、動画1本ぶんで抜く場面の数
_RECENT = 30  # 最多・最少を比べる、直前の試合数


@dataclass(frozen=True)
class DecoratedGroup:
    """1グループ分の結果。sources は 元録画 → つなぐときに使う動画。"""

    sources: Mapping[Path, Path] = field(default_factory=dict)
    undecorated: tuple[Path, ...] = ()
    outcomes: Mapping[str, MatchOutcome] = field(default_factory=dict)
    thumbnail: DrawnThumbnail | None = None
    name: str = ""  # サムネイルの案を覚えておくための、動画の名前

    def source_of(self, video: Path) -> Path:
        return self.sources.get(video, video)


class MatchDecorationService:
    """グループの試合に演出を付ける。付けられない試合があっても編集は続ける。

    つなぐ動画の形式がそろうよう、1グループの中では、すべての試合を同じ
    形式で作り直すか、すべて元録画のまま使うかのどちらかにする。
    """

    def __init__(
        self,
        decorator: MatchDecorator,
        logger: LoggerPort,
        battles: BattleHistoryRepositoryPort | None = None,
        board: DecorationBoard | None = None,
    ) -> None:
        self._decorator = decorator
        self._board = board or DecorationBoard()
        self._battles = battles
        self._logger = logger

    def is_available(self) -> bool:
        return self._decorator.is_available()

    async def decorate_group(
        self,
        group: Sequence[VideoAsset],
        on_match: Callable[[int], None],
        cancel_event: Event,
        *,
        joins_in_place: bool = True,
    ) -> DecoratedGroup:
        """on_match には、取りかかる試合の番号（0から）を渡す。

        joins_in_place は、つなぎ終えた試合から順に消していくか。そうでなければ、
        つなぐ前と後の2本分の容量を見込む。
        """
        videos = tuple(asset.video for asset in group)
        workspace = await asyncio.to_thread(self._decorator.prepare_workspace)
        sizes = [
            int(self._decorator.size_of(video) * _SPACE_RATIO)
            for video in videos
        ]
        if not self._has_space(
            sum(sizes) + _joining_space(sizes, joins_in_place)
        ):
            return DecoratedGroup(undecorated=videos)
        sources: dict[Path, Path] = {}
        failed: list[VideoAsset] = []
        history = await asyncio.to_thread(self._decorator.load_history)
        records = await asyncio.to_thread(self._decorator.load_records)
        battles = await asyncio.to_thread(self._load_battles)
        tallies = _tallies(battles)
        outcomes: dict[str, MatchOutcome] = {}
        matches = tuple(
            LineupMatch(asset.video, _won(asset)) for asset in group
        )
        self._board.begin(
            tuple(f"recorded/{asset.video.name}" for asset in group)
        )
        for i, asset in enumerate(group):
            output = workspace / f"{i:03d}{asset.video.suffix}"
            key = self._decorator.match_key(asset)
            self._board.start_match(i)
            on_match(i)
            try:
                outcomes[key] = await self._decorator.decorate(
                    asset,
                    output,
                    MatchPast(
                        _lines_before(history | _spoken(outcomes), key),
                        _recent_before(tallies, asset),
                        tuple(
                            r
                            for r in _merged(records, outcomes)
                            if r.key < key
                        ),
                        _standing_before(battles, asset),
                    ),
                    cancel_event,
                    opening=i == 0,  # つないだ動画の先頭だけに付ける
                    shots=max(1, -(-_SCENES // len(group))),
                    lineup=Lineup(i, matches) if len(matches) > 1 else None,
                )
            except MatchDecorationError as exc:
                self._logger.warning(
                    "演出を付けられないため、演出なしで編集します",
                    video=str(asset.video),
                    reason=str(exc),
                )
                failed.append(asset)
                self._board.finish_match(i, succeeded=False)
                continue
            sources[asset.video] = output
            self._board.finish_match(i, succeeded=True)
        if not sources:
            self._board.clear()
            return DecoratedGroup(undecorated=videos)
        try:
            if failed:
                self._board.set_stage("aligning")
            for asset in failed:
                output = workspace / f"plain-{len(sources):03d}"
                output = output.with_suffix(asset.video.suffix)
                await self._decorator.reencode(
                    asset,
                    output,
                    cancel_event,
                )
                sources[asset.video] = output
        except MatchDecorationError as exc:
            self._logger.warning(
                "形式をそろえられないため、グループ全体を演出なしで編集します",
                reason=str(exc),
            )
            self._board.clear()
            await asyncio.to_thread(self._decorator.prepare_workspace)
            return DecoratedGroup(undecorated=videos)
        # 描いている間に減った空きも含めて、つなぐ前にもう一度確かめる
        sizes = [self._decorator.size_of(path) for path in sources.values()]
        if not self._has_space(_joining_space(sizes, joins_in_place)):
            self._board.clear()
            await asyncio.to_thread(self._decorator.prepare_workspace)
            return DecoratedGroup(undecorated=videos)
        name = self._session_name(group)
        self._board.set_stage("thumbnail")
        return DecoratedGroup(
            sources,
            tuple(asset.video for asset in failed),
            outcomes,
            await self._draw_thumbnail(group, name, cancel_event),
            name,
        )

    def _session_name(self, group: Sequence[VideoAsset]) -> str:
        keys = [self._decorator.match_key(asset) for asset in group]
        return f"{keys[0]}-{keys[-1]}x{len(keys)}"

    async def _draw_thumbnail(
        self, group: Sequence[VideoAsset], name: str, cancel_event: Event
    ) -> DrawnThumbnail | None:
        """作れなければ None。いつものサムネイルデザインを使う。"""
        metadata = group[0].metadata
        result = metadata.result if metadata else None
        if (
            not isinstance(result, BattleResult)
            or result.match is None
            or result.rule is None
        ):
            return None
        designs = await asyncio.to_thread(self._decorator.load_designs)
        gaps = await asyncio.to_thread(self._load_gaps)
        request = ThumbnailRequest(
            session=_session(group, gaps),
            keys=tuple(self._decorator.match_key(a) for a in group),
            match_name=result.match.value.split("(")[0],
            rule=result.rule,
            used=tuple(d for n, d in designs.items() if n != name),
            fixed=designs.get(name),
        )
        try:
            return await self._decorator.draw_thumbnail(request, cancel_event)
        except MatchDecorationError as exc:
            self._logger.warning(
                "ソマルのサムネイルを作れないため、"
                "サムネイルデザインで作ります",
                reason=str(exc),
            )
            return None

    async def discard(self) -> None:
        """途中のファイルを消す。中止・失敗のときにも呼ぶ。"""
        self._board.clear()
        await asyncio.to_thread(self._decorator.clear_workspace)

    async def remember(self, decorated: DecoratedGroup) -> None:
        """使った句と試合の記録を残す。編集が確定した後に呼ぶ。"""
        if not decorated.outcomes:
            return
        history = await asyncio.to_thread(self._decorator.load_history)
        await asyncio.to_thread(
            self._decorator.save_history,
            history | _spoken(decorated.outcomes),
        )
        records = await asyncio.to_thread(self._decorator.load_records)
        await asyncio.to_thread(
            self._decorator.save_records,
            _merged(records, decorated.outcomes),
        )
        if decorated.thumbnail:
            designs = await asyncio.to_thread(self._decorator.load_designs)
            designs.pop(decorated.name, None)
            designs[decorated.name] = decorated.thumbnail.design
            await asyncio.to_thread(self._decorator.save_designs, designs)

    def _load_battles(self) -> list[RecordingMetadata]:
        """これまでの試合。読めなければ、比べないだけにする。"""
        if self._battles is None:
            return []
        try:
            return [entry.metadata for entry in self._battles.list_all()]
        except (OSError, ValueError) as exc:
            self._logger.warning("対戦履歴を読めません", error=str(exc))
            return []

    def _load_gaps(self) -> list[datetime]:
        """勝敗・マッチ・ルールのどれかが分からない試合の時刻。"""
        return [
            m.started_at
            for m in self._load_battles()
            if m.started_at
            and not (
                m.judgement
                and isinstance(m.result, BattleResult)
                and m.result.match
                and m.result.rule
            )
        ]

    def _has_space(self, needed: int) -> bool:
        needed += _SPACE_MARGIN
        free = self._decorator.free_space()
        if free >= needed:
            return True
        self._logger.warning(
            "空き容量が足りないため、演出なしで編集します",
            needed_bytes=needed,
            free_bytes=free,
        )
        return False


def _won(asset: VideoAsset) -> bool | None:
    judgement = asset.metadata.judgement if asset.metadata else None
    return None if judgement is None else judgement is Judgement.WIN


def _joining_space(sizes: Sequence[int], in_place: bool) -> int:
    """演出入りの動画をつなぐときに、さらに要る容量。"""
    return max(sizes, default=0) if in_place else sum(sizes)


def _session(group: Sequence[VideoAsset], gaps: Sequence[datetime]) -> Session:
    out: list[SessionMatch] = []
    before: datetime | None = None
    for asset in group:
        m = asset.metadata
        started = m.started_at if m else None
        rate = m.rate if m else None
        out.append(
            SessionMatch(
                won=_won(asset),
                kill=(
                    m.result.kill
                    if m and isinstance(m.result, BattleResult)
                    else None
                ),
                xp=int(rate.xp) if isinstance(rate, XP) else None,
                follows_gap=bool(
                    before
                    and started
                    and any(before < t < started for t in gaps)
                ),
            )
        )
        before = started
    return Session(tuple(out))


def _spoken(outcomes: Mapping[str, MatchOutcome]) -> SpokenHistory:
    return {key: outcome.lines for key, outcome in outcomes.items()}


def _merged(
    records: Sequence[MatchRecord], outcomes: Mapping[str, MatchOutcome]
) -> list[MatchRecord]:
    """今回の分を足した記録。やり直した試合は置き換える。"""
    rows = {r.key: r for r in records}
    rows |= {o.record.key: o.record for o in outcomes.values() if o.record}
    return sorted(rows.values(), key=lambda r: r.key)


def _tallies(
    battles: Sequence[RecordingMetadata],
) -> list[tuple[datetime, Tally]]:
    out: list[tuple[datetime, Tally]] = []
    for metadata in battles:
        result = metadata.result
        if metadata.started_at and isinstance(result, BattleResult):
            tally = Tally(result.kill, result.death, result.special)
            out.append((metadata.started_at, tally))
    return sorted(out, key=lambda row: row[0])


def _standing_before(
    battles: Sequence[RecordingMetadata], asset: VideoAsset
) -> Standing | None:
    """同じステージとルールの勝敗。履歴が無ければ「初めて」とも言わない。"""
    m = asset.metadata
    result = m.result if m else None
    if (
        not battles
        or m is None
        or m.started_at is None
        or not isinstance(result, BattleResult)
        or result.rule is None
        or result.stage is None
    ):
        return None
    same = [
        b.judgement
        for b in battles
        if b.started_at
        and b.started_at < m.started_at
        and isinstance(b.result, BattleResult)
        and (b.result.rule, b.result.stage) == (result.rule, result.stage)
    ]
    won, lost = same.count(Judgement.WIN), same.count(Judgement.LOSE)
    if same and not won + lost:  # 勝敗の分からない試合しか無い
        return None
    return Standing(result.stage.value, result.rule.value, won, lost)


def _recent_before(
    tallies: Sequence[tuple[datetime, Tally]], asset: VideoAsset
) -> tuple[Tally, ...]:
    started = asset.metadata.started_at if asset.metadata else None
    if started is None:
        return ()
    return tuple(tally for t, tally in tallies if t < started)[-_RECENT:]


def _lines_before(history: SpokenHistory, key: str) -> tuple[str, ...]:
    """この試合より前に使った句。やり直しても同じ句になるようにする。"""
    out: list[str] = []
    for name, lines in history.items():
        if name == key:
            break
        out += lines
    return tuple(out)
