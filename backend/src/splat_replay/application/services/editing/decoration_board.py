"""演出を付けている途中の状況を持つ。画面はこれを繰り返し読む。

通知の履歴に積むと件数があふれるので、今の状態だけを持つ。開き直した画面も、
読み直せば追いつける。
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from splat_replay.application.interfaces.decoration_progress import (
    DecorationSnapshot,
)

MatchStatus = Literal["pending", "active", "done", "failed"]
# matches: 試合の演出 / aligning: 演出なしの試合の形式合わせ
Stage = Literal["matches", "aligning", "thumbnail"]
Variant = Literal["raw", "decorated"]


@dataclass
class _Match:
    video_id: str
    status: MatchStatus = "pending"
    snapshot: DecorationSnapshot = DecorationSnapshot("reading")
    images: Path | None = None


class DecorationBoard:
    """DecorationObserver の実装。複数のスレッドから呼んでよい。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token = ""
        self._matches: list[_Match] = []
        self._current: int | None = None
        self._stage: Stage = "matches"
        self._paused = False
        self._steps = 0
        self._thumbnail_images: Path | None = None

    def begin(self, video_ids: Sequence[str]) -> None:
        """1グループの演出を始める。"""
        with self._lock:
            self._reset()
            self._token = uuid.uuid4().hex
            self._matches = [_Match(video_id) for video_id in video_ids]

    def clear(self) -> None:
        with self._lock:
            self._reset()

    def _reset(self) -> None:
        self._token = ""
        self._matches = []
        self._current = None
        self._stage = "matches"
        self._paused = False
        self._steps = 0
        self._thumbnail_images = None

    def start_match(self, index: int) -> None:
        with self._lock:
            if 0 <= index < len(self._matches):
                self._current = index
                self._matches[index].status = "active"

    def finish_match(self, index: int, *, succeeded: bool) -> None:
        with self._lock:
            if 0 <= index < len(self._matches):
                status: MatchStatus = "done" if succeeded else "failed"
                self._matches[index].status = status

    def set_stage(self, stage: Stage) -> None:
        with self._lock:
            self._stage = stage
            self._current = None

    def update(self, snapshot: DecorationSnapshot, images: Path) -> None:
        with self._lock:
            if snapshot.phase == "thumbnail":
                self._steps = snapshot.steps
                self._thumbnail_images = images
            elif self._current is not None:
                match = self._matches[self._current]
                match.snapshot = snapshot
                match.images = images

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused

    def view(self) -> dict[str, object]:
        """画面へ返す内容。演出をしていなければ active が False。"""
        with self._lock:
            if not self._token:
                return {"active": False}
            return {
                "active": True,
                "token": self._token,
                "stage": self._stage,
                "current": self._current,
                "paused": self._paused,
                "thumbnail_steps": self._steps,
                "matches": [
                    {
                        "video_id": match.video_id,
                        "status": match.status,
                        **_row(match.snapshot),
                    }
                    for match in self._matches
                ],
            }

    def frame_image(
        self, token: str, index: int, variant: Variant, number: int
    ) -> Path | None:
        """出来ているコマの絵。番号だけを受け取り、任意のパスは読ませない。"""
        with self._lock:
            if token != self._token or not 0 <= index < len(self._matches):
                return None
            match = self._matches[index]
            ready = any(
                f.number == number and f.ready for f in match.snapshot.frames
            )
            if match.images is None or not ready:
                return None
            return match.images / f"{variant}-{number}.jpg"

    def thumbnail_image(self, token: str, step: int) -> Path | None:
        with self._lock:
            if token != self._token or not 0 <= step < self._steps:
                return None
            if self._thumbnail_images is None:
                return None
            return self._thumbnail_images / f"step-{step}.jpg"


def _row(snapshot: DecorationSnapshot) -> dict[str, object]:
    return {
        "phase": snapshot.phase,
        "done": snapshot.done,
        "total": snapshot.total,
        "frames": [asdict(frame) for frame in snapshot.frames],
        "cards": [asdict(card) for card in snapshot.cards],
    }
