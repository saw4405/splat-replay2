"""試合の録画に演出を付けるポート。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Protocol

from splat_replay.domain.models import VideoAsset
from splat_replay.domain.models.match_story import (
    MatchRecord,
    Standing,
    Tally,
)
from splat_replay.domain.models.rule import Rule
from splat_replay.domain.services.session_thumbnail import Session

SpokenHistory = dict[str, tuple[str, ...]]  # 試合ごとの、使った句。古い順


@dataclass(frozen=True)
class MatchPast:
    """この試合より前のこと。同じ演出の繰り返しを避け、数を比べるのに使う。"""

    lines: tuple[str, ...] = ()  # 使った句
    recent: tuple[Tally, ...] = ()  # 最近の試合の成績
    records: tuple[MatchRecord, ...] = ()  # 演出を付けた試合の記録。古い順
    standing: Standing | None = None  # 数えられなければ None


@dataclass(frozen=True)
class LineupMatch:
    video: Path
    won: bool | None  # 勝敗が分からなければ None


@dataclass(frozen=True)
class Lineup:
    """同じ動画に入る全試合。射出まで並べて見せる。index はこの試合。"""

    index: int
    matches: tuple[LineupMatch, ...]


@dataclass(frozen=True)
class MatchOutcome:
    """演出を付けた結果。次の試合のために残す。"""

    lines: tuple[str, ...] = ()
    record: MatchRecord | None = None


@dataclass(frozen=True)
class ThumbnailRequest:
    """複数の試合をまとめた動画のサムネイル。keys は試合の識別子。"""

    session: Session
    keys: tuple[str, ...]
    match_name: str
    rule: Rule
    used: tuple[str, ...]  # これまでに使った案。古い順
    fixed: str | None = None  # 同じ動画を作り直すときの、前に選んだ案


@dataclass(frozen=True)
class DrawnThumbnail:
    image: bytes
    design: str


class MatchDecorationError(RuntimeError):
    """この試合には演出を付けられない。"""


class MatchDecorator(Protocol):
    """元録画と同じ長さの動画を作る。元録画には触れない。"""

    def is_available(self) -> bool:
        """演出の素材がそろっているか。"""
        ...

    def prepare_workspace(self) -> Path:
        """途中のファイルの置き場を空にして返す。"""
        ...

    def clear_workspace(self) -> None:
        """途中のファイルを置き場ごと消す。"""
        ...

    def free_space(self) -> int:
        """途中のファイルの置き場で使える容量（バイト）。"""
        ...

    def size_of(self, video: Path) -> int:
        """録画の大きさ（バイト）。"""
        ...

    def match_key(self, asset: VideoAsset) -> str:
        """録画の保存先が変わっても同じになる、試合の識別子。"""
        ...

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
        """演出入りの動画を output に作る。

        opening なら、このあとの見どころを冒頭で予告する。shots は、
        サムネイル用に抜いておく場面の数。lineup があれば、射出まで全試合を
        並べる。
        """
        ...

    async def reencode(
        self,
        asset: VideoAsset,
        output: Path,
        cancel_event: Event,
    ) -> None:
        """演出入りの動画とつなげる形式で、録画のまま書き出す。"""
        ...

    def load_history(self) -> SpokenHistory: ...

    def save_history(self, history: SpokenHistory) -> None: ...

    def load_records(self) -> list[MatchRecord]: ...

    def save_records(self, records: Sequence[MatchRecord]) -> None: ...

    async def draw_thumbnail(
        self, request: ThumbnailRequest, cancel_event: Event
    ) -> DrawnThumbnail:
        """演出を付けるときに抜いた場面で描く。作業場所を消す前に呼ぶ。"""
        ...

    def load_designs(self) -> dict[str, str]:
        """動画ごとの、使ったサムネイルの案。古い順。"""
        ...

    def save_designs(self, designs: dict[str, str]) -> None: ...
