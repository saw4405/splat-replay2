"""「◯◯で やられた！」の◯◯が、スペシャルかどうかを読む。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

import cv2
import numpy as np

from .matching import Array, Image
from .ocr import distance, plain, read_line

TEXT_BOX = (680, 350, 1240, 470)
WHITE = 190  # 白い文字だけを残す明るさ
_SUB = (
    "スプラッシュボム キューバンボム クイックボム スプリンクラー "
    "スプラッシュシールド タンサンボム カーリングボム ロボットボム "
    "ジャンプビーコン ポイントセンサー トラップ ポイズンミスト "
    "ラインマーカー トーピード"
).split()
SPECIALS = (
    "ウルトラショット グレートバリア ショクワンダー マルチミサイル "
    "アメフラシ ナイスダマ ホップソナー キューインキ メガホンレーザー5.1ch "
    "ジェットパック ウルトラハンコ カニタンク サメライド トリプルトルネード "
    "エナジースタンド デコイチラシ テイオウイカ ウルトラチャクチ "
    "スミナガシート"
).split()
_OBJECT = ("ガチホコショット", "ガチホコの爆発")


def _spread(m: Array, r: int) -> Array:
    out = np.zeros_like(np.asarray(m, bool))
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out |= np.roll(np.roll(np.asarray(m, bool), dy, 0), dx, 1)
    return out


def _still_text(masks: Array) -> Image | None:
    """文字が止まっている続き3コマで、3コマとも白い画素だけを残す。"""
    st = np.asarray(masks, bool)
    best: tuple[float, Array] | None = None
    for j in range(len(st) - 2):
        a, b, c = st[j : j + 3, 8:62]
        both = a & b & c
        # 文字の行の上は空いている
        if 0.02 < both.mean() < 0.3 and both[:6].mean() < 0.12:
            v = float(both.sum() / max(1, (a | b | c).sum()))
            if best is None or v > best[0]:
                best = (v, both)
    if best is None or best[0] < 0.45:
        return None
    return best[1].astype(np.uint8) * 255


def _ocr(im: Image, scale: float) -> str:
    framed = cv2.copyMakeBorder(
        im, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=(0,)
    )
    large = 255 - cv2.resize(
        framed, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
    )
    out = read_line(large.astype(np.uint8))
    if len(out) <= 2:
        return ""
    tail = r"[てでくる<るうーー\-.'』「\s\d]{1,3}$"
    return re.sub(tail, "", out.replace(" ", ""))


class DeathCauseReader:
    def __init__(
        self,
        known: Mapping[str, Array],
        weapons: Collection[str],
        enemies: Collection[str],
    ) -> None:
        self._known = known  # 目で確かめた「◯◯で」の札
        self._enemies = enemies
        self._words = (
            dict.fromkeys(weapons, "weapon")
            | dict.fromkeys(_SUB, "sub")
            | dict.fromkeys(SPECIALS, "special")
            | dict.fromkeys(_OBJECT, "object")
        )

    def read(self, masks: Array) -> tuple[str, bool] | None:
        """(名前, ブキか)。確かに読めなければ None。"""
        im = _still_text(masks)
        if im is None:
            return None
        name = self._match(im > 0)
        if name is None:
            name = self._recognize(im)
        if name is None:
            return None
        return name, self._words.get(name, "weapon") == "weapon"

    def _match(self, im: Array) -> str | None:
        """最も近い札。互いの文字に含まれる割合の小さいほうで比べる。"""
        m = np.asarray(im, bool)
        fat = _spread(m, 2)
        s: list[tuple[float, str]] = []
        for name, known in self._known.items():
            t = np.asarray(known, bool)
            inside = (m & _spread(t, 1)).sum() / max(1, m.sum())
            covered = (t & fat).sum() / max(1, t.sum())
            s.append((float(min(inside, covered)), name))
        s.sort(reverse=True)
        clear = len(s) < 2 or s[0][0] - s[1][0] > 0.1
        return s[0][1] if s and s[0][0] > 0.85 and clear else None

    def _recognize(self, im: Image) -> str | None:
        """文字認識の結果に最も近い名前。2番手と僅差なら決めない。"""
        texts = [plain(_ocr(im, k)) for k in (1.0, 1.5, 0.75)]
        reads = [r for r in texts if len(r) >= 2]
        if not reads:
            return None
        s: list[tuple[float, str]] = []
        for word in self._words:
            p = plain(word)
            far = min(distance(r, p) / max(len(r), len(p)) for r in reads)
            # 相手の編成にあるブキは少し優先する
            s.append((far - (0.12 if word in self._enemies else 0), word))
        s.sort()
        if s[0][0] > 0.55 or s[1][0] - s[0][0] < 0.04:
            return None
        return s[0][1] if _fits(im, s[0][1]) else None


def weapon_names(folder: Path) -> list[str]:
    """アプリのブキの見本のファイル名から、名前の一覧を作る。"""
    tail = r"((_variant|_appearance)_\d+)?(_mask)?$"
    return sorted(
        {
            re.sub(tail, "", unicodedata.normalize("NFC", p.stem))
            for p in folder.glob("*.png")
        }
    )


def _fits(im: Image, name: str) -> bool:
    """文字の幅が名前の長さに見合うか。末尾の読み落としを防ぐ。"""
    x: Sequence[int] = [int(v) for v in np.flatnonzero(im.any(0))]
    each = (x[-1] - x[0] - 45) / len(name)  # 45 は「 で」の分
    return 20 < each < 30
