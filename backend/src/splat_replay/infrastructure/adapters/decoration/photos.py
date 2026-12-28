"""見せ場の瞬間を録画から選んで、写真として保存しておく。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.services.match_result import highlight_panels

from .errors import DecorationError
from .gate import Gate
from .media import read_frames
from .painting.compositing import Image

SCENE = np.s_[285:870, 570:1350]  # 上の表示と下の通知を入れない、真ん中だけ
_FPS, _COUNT = 20, 7  # たおした直後の0.3秒から選ぶ
_STAY = 1.75  # 撮ってから、画面の右下に残る秒数


@dataclass(frozen=True)
class Photo:
    at: float  # 撮った時刻
    until: float  # 試合の画面から消す時刻
    path: Path  # そのときの画面全体
    text: str


def plan_photos(
    source: Path, match: MatchReading, folder: Path, gate: Gate
) -> tuple[Photo, ...]:
    """見せ場ごとに1枚。勝敗画面で答え合わせをするので、最大3枚。"""
    folder.mkdir(exist_ok=True)
    shots: list[tuple[float, Path, str]] = []
    for i, panel in enumerate(highlight_panels(match)):
        at, picture = _best(source, panel.t, gate)
        path = folder / f"photo{i}.png"
        if not cv2.imwrite(str(path), picture):
            raise DecorationError("見せ場の写真を保存できません")
        shots.append((at, path, panel.text))
    # やられた・マップを開いた・終わった・次を撮ったら、早めに消す
    cuts = [d.t for d in match.deaths] + [a for a, _ in match.maps]
    cuts += [at for at, _, _ in shots]
    cuts += [match.finish.t] if match.finish else []
    return tuple(
        Photo(at, min([at + _STAY, *(c for c in cuts if c > at)]), path, text)
        for at, path, text in shots
    )


def _best(source: Path, t: float, gate: Gate) -> tuple[float, Image]:
    """相手が弾けて、画面が1色に埋まらず、物がはっきり写った瞬間。"""
    found: list[tuple[float, float, Image]] = []
    for i, f in enumerate(
        read_frames(source, fps=_FPS, start=t - 0.004, count=_COUNT, gate=gate)
    ):
        late = i / _FPS
        found.append((_clarity(f) - 1.5 * abs(late - 0.15), t + late, f))
    if not found:
        raise DecorationError(f"{t:.1f}秒の映像を読めません")
    _, at, picture = max(found, key=lambda row: row[0])
    return at, picture


def _clarity(f: Image) -> float:
    """色の種類の多さと、真ん中の細かさ。"""
    small = cv2.resize(f[SCENE], (260, 195), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    share = cv2.calcHist(
        [lab], [0, 1, 2], None, [6, 8, 8], [0, 256, 0, 256, 0, 256]
    ).ravel()
    share = share[share > 0] / share.sum()
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)[50:150, 70:190]
    detail = float(cv2.Laplacian(gray, cv2.CV_32F).std())
    return float(-(share * np.log2(share)).sum()) + 0.035 * min(40.0, detail)
