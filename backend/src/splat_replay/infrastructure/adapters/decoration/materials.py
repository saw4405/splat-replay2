"""サムネイルに使う場面と自分の姿を、演出を付けるついでに録画から抜く。"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading

from .gate import Gate
from .media import read_frames
from .painting.compositing import Color, Image

_INFO = "info.json"


@dataclass(frozen=True)
class Materials:
    """1試合分の素材。"""

    us: Color
    them: Color
    scenes: tuple[Path, ...]  # 見栄えのする順
    hero: Path | None


def _hidden_times(match: MatchReading) -> list[tuple[float, float]]:
    """画面が隠れている間と、「やられた!」と味方の名前が出ている間。"""
    out = [(a - 1, b + 1) for a, b in match.hide]
    out += [(d.t - 1, (d.until or d.t + 6) + 2) for d in match.deaths]
    down = 0
    for s in match.squad:
        if s.us is None:
            continue
        if s.us.count("x") > down:
            out.append((s.t - 1, s.t + 5))
        down = s.us.count("x")
    return out


def _appeal(im: Image) -> float:
    """色の鮮やかさと、写っている物の多さ。"""
    small = cv2.resize(im, (240, 135), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    vivid = ((hsv[..., 1] > 140) & (hsv[..., 2] > 110)).mean()
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    detail = cv2.Laplacian(gray, cv2.CV_32F).std()
    return float(vivid * min(detail, 45))


def save_materials(
    path: Path,
    match: MatchReading,
    hero: Path | None,
    folder: Path,
    count: int,
    gate: Gate,
) -> None:
    """撃破の直前を優先し、近い時刻の似た場面は1つにする。

    抜くのは画面の真ん中だけ（上の生存表示・下の通知・名前を入れない）。
    """
    folder.mkdir(parents=True, exist_ok=True)
    hidden, end = _hidden_times(match), match.duration
    own = [k - 0.3 for k in match.strikes]
    rest = np.linspace(25, end - 40, max(10, count)).tolist()
    found: list[tuple[float, float, Image]] = []
    for i, t in enumerate([*own, *rest]):
        if not 15 < t < end - 30 or any(a <= t <= b for a, b in hidden):
            continue
        for f in read_frames(
            path, fps=60, start=t - 0.004, count=1, gate=gate
        ):
            im = f[215:890, 360:1560].copy()
            bonus = 1.3 if i < len(own) else 1.0
            found.append((_appeal(im) * bonus, t, im))
    found.sort(key=lambda q: -q[0])
    kept: list[float] = []
    for _, t, im in found:
        if len(kept) >= count or any(abs(t - u) <= 4 for u in kept):
            continue
        name = folder / f"scene{len(kept):02d}.jpg"
        cv2.imwrite(str(name), im, [cv2.IMWRITE_JPEG_QUALITY, 94])
        kept.append(t)
    if hero is not None and hero.exists():
        shutil.copy(hero, folder / "hero.png")
    info = {"us": list(match.us), "them": list(match.them)}
    (folder / _INFO).write_text(json.dumps(info), encoding="utf-8")


def load_materials(folder: Path) -> Materials | None:
    """書き終わっていなければ None。"""
    try:
        info = json.loads((folder / _INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    us, them = (tuple(int(v) for v in info[k]) for k in ("us", "them"))
    hero = folder / "hero.png"
    return Materials(
        (us[0], us[1], us[2]),
        (them[0], them[1], them[2]),
        tuple(sorted(folder.glob("scene*.jpg"))),
        hero if hero.exists() else None,
    )
