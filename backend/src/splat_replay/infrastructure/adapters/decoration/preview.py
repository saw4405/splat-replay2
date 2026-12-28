"""途中の様子を作業フォルダと画像に書き出す。

画面に見せるためだけのもので、書けなくても演出は続ける。
"""

from __future__ import annotations

import os
import threading
from collections.abc import Sequence
from dataclasses import asdict, replace
from pathlib import Path

import cv2

from splat_replay.application.interfaces.decoration_progress import (
    DecorationCard,
    DecorationFrame,
    DecorationSnapshot,
)
from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.services.match_climax import Climax, ClimaxPlan
from splat_replay.domain.services.match_dream import plan_dreams

from .job import JobFolder
from .painting.character import hidden
from .painting.compositing import Image
from .painting.overlay import Extras
from .painting.wings import MORPH, evolutions

_SHOT = (960, 540)
_SHOTS = 16  # 演出の場面とは別に、等間隔で抜くコマ数
_TAIL = 12  # 末尾は読めないことがあるので避けるコマ数
_STAGES = 8  # サムネイルの途中の絵の上限
_WINGS_SHOWN = 0.6  # 翼の形が落ち着いて見える、最短の秒数


def save_picture(path: Path, image: Image, size: tuple[int, int]) -> None:
    """縮めて JPEG で置く。書き途中を読ませないよう、別名から置き換える。"""
    try:
        small = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        # Windows の OpenCV は日本語のパスに書けない
        ok, data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(".part")
        part.write_bytes(data.tobytes())
        os.replace(part, path)
    except Exception as exc:  # 画面用の絵のために、演出を失敗させない
        print(f"途中の絵を書けません: {exc}")


def save_shot(folder: Path, variant: str, number: int, image: Image) -> None:
    save_picture(folder / f"{variant}-{number}.jpg", image, _SHOT)


class StatusWriter:
    """作業プロセスの本体だけが使う。複数のスレッドから呼んでよい。"""

    def __init__(self, folder: JobFolder, images: Path | None) -> None:
        self._folder = folder
        self.images = images
        self._lock = threading.Lock()
        self._snapshot = DecorationSnapshot("reading")

    def reading(self, done: int, total: int) -> None:
        self._put(DecorationSnapshot("reading", done, total))

    def plan(
        self,
        frames: Sequence[DecorationFrame],
        cards: Sequence[DecorationCard],
    ) -> None:
        self._put(
            DecorationSnapshot(
                "drawing", frames=tuple(frames), cards=tuple(cards)
            )
        )

    def drawn(self, done: int, total: int) -> None:
        if self.images is None:
            return
        frames = tuple(
            replace(
                f,
                ready=(self.images / f"raw-{f.number}.jpg").exists()
                and (self.images / f"decorated-{f.number}.jpg").exists(),
            )
            for f in self._snapshot.frames
        )
        self._put(
            replace(self._snapshot, done=done, total=total, frames=frames)
        )

    def finishing(self) -> None:
        self._put(replace(self._snapshot, phase="finishing"))

    def thumbnail(self, stages: Sequence[Image]) -> None:
        """描いた順の途中の絵を、間引いて置く。最後は完成した絵。"""
        if self.images is None or not stages:
            return
        count = min(_STAGES, len(stages))
        step = (len(stages) - 1) / max(1, count - 1)
        for i in range(count):
            picture = stages[round(i * step)]
            size = (picture.shape[1], picture.shape[0])
            save_picture(self.images / f"step-{i}.jpg", picture, size)
        self._put(DecorationSnapshot("thumbnail", steps=count))

    def _put(self, snapshot: DecorationSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot
            try:
                self._folder.write_status(asdict(snapshot))
            except (
                OSError
            ) as exc:  # Windows では、読まれている間は置き換えられない
                print(f"途中の状態を書けません: {exc}")


def _climax_label(climax: Climax) -> str:
    if climax.kind == "wipe":
        return "全滅！"
    first, second = climax.rows
    if climax.kind == "lead":
        return "先手！" if first == "さきに" else "逆転！"
    return "先制された" if first == "相手が" else second


def _wings(
    match: MatchReading, extras: Extras
) -> list[tuple[str, str, float]]:
    """翼の進化。いちばん進んだ形が、切り替わり終えて見えている時を写す。"""
    if extras.drinks is None:
        return []
    spans: list[tuple[int, float, float]] = []  # (段階, 見え始め, 長さ)
    for effect in extras.drinks.mine:
        if not match.zero <= effect.start < match.play[1]:
            continue
        times = evolutions(effect, match.strikes)
        for level, t in enumerate(times, 1):
            end = times[level] if level < len(times) else effect.end
            spans.append((level, t + MORPH, end - t - MORPH))
    if not spans:
        return []
    clear = [row for row in spans if row[2] >= _WINGS_SHOWN]
    _, start, length = (
        max(clear) if clear else max(spans, key=lambda row: row[2])
    )
    shown = start + max(0.0, min(_WINGS_SHOWN, length)) * 0.6
    return [("wings", "翼の進化", shown)] * len(spans)


def _dreams_and_drinks(
    match: MatchReading, extras: Extras
) -> list[tuple[str, str, float]]:
    """ドリンクで生える翼と、やられている間の夢。"""
    found = _wings(match, extras)
    if extras.drinks:
        found += [
            ("drink", "ドリンク", min(effect.start + 1.2, effect.end - 0.1))
            for effect in extras.drinks.mine
            if match.zero <= effect.start < match.play[1]
        ]
    if extras.dreams:
        found += [
            ("dream", "夢", d.start + d.span * 0.5) for d in plan_dreams(match)
        ]
    return found


def _scenes(
    match: MatchReading, extras: Extras
) -> list[tuple[str, str, float]]:
    """描く演出の（種類, 名前, 写る時刻）。描画に渡す計画と同じ値から作る。"""
    found: list[tuple[str, str, float]] = []
    if extras.opening:
        found.append(
            ("opening", "予告", extras.opening[1].scene.seconds * 0.5)
        )
    if extras.lineup:  # 前へ出る直前の、全試合が並んだ画面
        found.append(("lineup", "全試合", extras.lineup.zoom - 0.1))
    plans = extras.scenes
    if plans and plans.spawn:
        ahead = 2.0 if plans.spawn.rival else 4.5
        found.append(("spawn", "登場", plans.spawn.at - ahead))
    if extras.standing:
        end = extras.standing.end
        found.append(("standing", "これまでの勝率", end - 0.8))
    found += [("photo", "見せ場の写真", p.at + 0.6) for p in extras.photos]
    found += _dreams_and_drinks(match, extras)
    if extras.special:
        name = extras.special_name or "スペシャル"
        found += [
            ("special", name, m.end + 1.2)
            for m in extras.special.moments
            if m.how == "use"
        ]
    climax = ClimaxPlan(match)
    for c in climax.climaxes:
        if hidden(match, c.t + 1.0) <= 0.5:
            found.append((c.kind, _climax_label(c), c.t + 1.0))
    if climax.closing:
        found.append(("closing", "延長で逆転", climax.closing.t + 1.0))
    elif match.overtime:
        found.append(("overtime", "延長", match.overtime[0] + 1.5))
    found += [
        ("knockout", "やられた", a + (b - a) * 0.4)
        for a, b in match.own_knockouts
    ]
    if match.finish:
        won = match.finish.kind == "win"
        found.append(
            ("finish", "勝ち！" if won else "負け…", match.finish.t + 1.0)
        )
    if plans and plans.result:
        found.append(("result", "リザルト", plans.result.begin + 2.2))
    return sorted(found, key=lambda row: row[2])


def plan_preview(
    match: MatchReading, extras: Extras, fps: int
) -> tuple[tuple[DecorationFrame, ...], tuple[DecorationCard, ...]]:
    """抜くコマと、演出の一覧。同じ名前の演出は1枚にまとめて数える。"""
    total = round(match.duration * fps)
    last = max(0, total - _TAIL)

    def number(seconds: float) -> int:
        return min(last, max(0, round(seconds * fps)))

    cards: dict[tuple[str, str], DecorationCard] = {}
    for kind, label, seconds in _scenes(match, extras):
        found = cards.get((kind, label))
        cards[(kind, label)] = (
            replace(found, count=found.count + 1)
            if found
            else DecorationCard(kind, label, 1, number(seconds))
        )
    numbers = {card.frame for card in cards.values()}
    numbers |= {
        min(last, round((i + 0.5) * total / _SHOTS)) for i in range(_SHOTS)
    }
    return (
        tuple(DecorationFrame(n, round(n / fps, 2)) for n in sorted(numbers)),
        tuple(cards.values()),
    )
