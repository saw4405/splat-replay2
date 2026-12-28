"""編成アイコンから8人のブキを読む。確かなものだけに名前を付ける。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence
from pathlib import Path

import cv2
import numpy as np

from ..gate import Gate
from ..media import read_frames
from .matching import Array, Image
from .squad import BAND, BAND_LEFT, lamp_center, read_lamps

_W, _H = 90, 100  # 見本の大きさ。間隔が89pxのときの画面と同じ縮尺
_CY = 67
_PAD = 10  # 位置のずれを許す幅
_BODY = np.zeros((_H, _W), np.float32)
_BODY[24:86, 10:82] = 1  # アイコンの外の背景は比べない
_TWINS = {
    a: b
    for x, y in (
        ("スプラチャージャー", "スプラスコープ"),
        ("スプラチャージャーコラボ", "スプラスコープコラボ"),
        ("スプラチャージャーFRST", "スプラスコープFRST"),
        ("リッター4K", "4Kスコープ"),
        ("リッター4Kカスタム", "4Kスコープカスタム"),
    )
    for a, b in ((x, y), (y, x))
}
Sample = tuple[str, Image, Array]  # 名前, 画像, ブキの形
Ranking = list[tuple[float, str]]


def _load(path: Path, mode: int) -> Array | None:
    # Windows の OpenCV は日本語のパスを開けない
    data = np.fromfile(path, np.uint8)
    return cv2.imdecode(data, mode)


def _samples(folder: Path) -> list[Sample]:
    out: list[Sample] = []
    for p in sorted(folder.glob("*.png")):
        if p.stem.endswith("_mask"):
            continue
        im = _load(p, cv2.IMREAD_UNCHANGED)
        mask = p.with_name(p.stem + "_mask.png")
        shape = (
            _load(mask, cv2.IMREAD_GRAYSCALE)
            if mask.exists()
            else im[..., 3]
            if im is not None and im.ndim == 3 and im.shape[2] == 4
            else None
        )
        if im is None or shape is None or im.shape[:2] != (_H, _W):
            continue
        stem = unicodedata.normalize("NFC", p.stem)
        name = re.sub(r"(_variant|_appearance)_\d+$", "", stem)
        out.append(
            (
                name,
                np.asarray(im)[..., :3].astype(np.uint8),
                np.asarray(shape) > 127,
            )
        )
    return out


def _icons(
    path: Path, start: float, ink: Array, gate: Gate
) -> list[Array | None]:
    """画面の左から8人分。動く背景は、コマの中央値で消える。"""
    got: list[list[Image]] = [[] for _ in range(8)]
    for f in read_frames(
        path, fps=3, start=start + 0.5, seconds=14, box=BAND, gate=gate
    ):
        lamps = read_lamps(f, ink)
        if lamps is None:
            continue
        for side in range(2):
            k = lamps.spacing[side] / 89
            for i in range(4):
                shares = np.asarray(lamps.shares)[side, i]
                # 立っていて、光っていないときだけ
                if shares.argmax() != 0 or shares[0] < 0.5:
                    continue
                x = lamp_center(side, i, lamps.spacing[side]) - BAND_LEFT
                m = np.array(
                    [
                        [1 / k, 0, _W / 2 - x / k + _PAD],
                        [0, 1 / k, _H / 2 - _CY / k + _PAD],
                    ],
                    np.float32,
                )
                size = (_W + 2 * _PAD, _H + 2 * _PAD)
                icon = cv2.warpAffine(f, m, size, flags=cv2.INTER_AREA)
                got[3 - i if side == 0 else 4 + i].append(
                    icon.astype(np.uint8)
                )
    return [
        np.median(np.stack(g), 0).astype(np.float32) if len(g) >= 5 else None
        for g in got
    ]


def _score(icon: Array, ink: Array, sample: Image, shape: Array) -> float:
    """ブキの色の相関と、形の重なりの平均。最もよい位置で比べる。"""
    x = np.asarray(icon, np.float32)
    away = np.abs(x - np.asarray(ink, np.float32)).max(2) > 60
    solid = away.astype(np.float32)
    m = np.asarray(shape).astype(np.float32)
    body = m * _BODY
    color = np.nan_to_num(
        cv2.matchTemplate(
            x,
            sample.astype(np.float32),
            cv2.TM_CCOEFF_NORMED,
            mask=np.repeat(m[..., None], 3, 2),
        ),
        nan=0,
        posinf=0,
        neginf=0,
    )
    both = cv2.matchTemplate(solid, body, cv2.TM_CCORR)
    around = cv2.matchTemplate(solid, _BODY, cv2.TM_CCORR)
    iou = both / (around + body.sum() - both + 1)
    return float((0.5 * np.clip(color, 0, 1) + 0.5 * iou).max())


def _rank(icon: Array | None, ink: Array, samples: list[Sample]) -> Ranking:
    """点数の高い順の候補。同じブキの別見本はまとめる。"""
    if icon is None:
        return []
    best: dict[str, float] = {}
    for name, image, shape in samples:
        s = _score(icon, ink, image, shape)
        best[name] = max(best.get(name, 0.0), s)
    return sorted(((v, k) for k, v in best.items()), reverse=True)


def _decide(got: Ranking, app: str | None) -> str | None:
    """アプリの判定と一致したか、2位を大きく引き離したときだけ決める。

    スコープの有無だけが違うブキは絵がほぼ同じなので、その2つの間にも
    差があるときに限る。
    """
    if len(got) < 2:
        return None
    (top, name), second = got[0], got[1][0]
    twin = next((v for v, k in got if k == _TWINS.get(name)), 0.0)
    if top - twin < 0.1:
        return None
    lead = top - second
    if name == app or lead >= 0.14 or (lead >= 0.10 and top >= 0.65):
        return name
    return None


def _settle(
    names: list[str | None],
    got: list[Ranking],
    app: Sequence[str],
    seen: Collection[str],
) -> list[str | None]:
    """決めきれない相手を、死因の文字で見えたブキで埋める。

    どの枠か1つに絞れるときだけにする。
    """
    out = list(names)
    known = len(app) == 8
    for name in sorted(set(seen) - {n for n in out[4:] if n}):
        free = [i for i in range(4, 8) if out[i] is None]
        told = [i for i in free if known and app[i] == name]
        if len(told) == 1 and list(app[4:]).count(name) == 1:
            out[told[0]] = name
        elif len(free) == 1:
            out[free[0]] = name
        elif free and all(got[i] for i in free):
            s = sorted(
                (
                    (next((v for v, k in got[i] if k == name), 0.0), i)
                    for i in free
                ),
                reverse=True,
            )
            clear = s[0][0] - s[1][0] >= 0.08
            if clear and got[s[0][1]][0][0] - s[0][0] < 0.1:
                out[s[0][1]] = name
    return out


def read_weapons(
    path: Path,
    start: float,
    ink: Array,
    folder: Path,
    app: Sequence[str],
    seen: Collection[str],
    gate: Gate,
) -> list[str | None]:
    """画面の左から8人分。seen は、死因の文字に出た相手のブキ。"""
    samples = _samples(folder)
    colors = np.asarray(ink)
    got = [
        _rank(icon, colors[i // 4], samples)
        for i, icon in enumerate(_icons(path, start, ink, gate))
    ]
    names = [
        _decide(g, app[i] if len(app) == 8 else None)
        for i, g in enumerate(got)
    ]
    return _settle(names, got, app, seen)
