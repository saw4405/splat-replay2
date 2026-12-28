"""演出を付けている途中の様子を、画面へ伝えるためのポート。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

# reading: 録画を読む / drawing: 映像を描く / finishing: 音とつなぎ合わせ
# thumbnail: サムネイルの途中の絵
DecorationPhase = Literal["reading", "drawing", "finishing", "thumbnail"]


@dataclass(frozen=True)
class DecorationFrame:
    """途中で見せるコマ。ready なら、元の絵と演出入りの絵がある。"""

    number: int
    seconds: float
    ready: bool = False


@dataclass(frozen=True)
class DecorationCard:
    """この試合に入れる演出。frame は、それが写るコマの番号。"""

    kind: str
    label: str
    count: int
    frame: int


@dataclass(frozen=True)
class DecorationSnapshot:
    """作業の今の状態。done と total は、今の段階の進み具合。"""

    phase: DecorationPhase
    done: int = 0
    total: int = 0
    frames: tuple[DecorationFrame, ...] = ()
    cards: tuple[DecorationCard, ...] = ()
    steps: int = 0  # サムネイルの途中の絵の枚数


class DecorationObserver(Protocol):
    def update(self, snapshot: DecorationSnapshot, images: Path) -> None:
        """images は、途中の絵の置き場所。"""
        ...

    def set_paused(self, paused: bool) -> None:
        """録画中は描画を待たせる。"""
        ...
