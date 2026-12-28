"""インクの飛沫と、厚みのある液体の塗り。"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

from ..assets import DecorationAssets
from .compositing import Color, Floats, Image, ease, over, sticker, tint

_LAST = 157  # 飛沫の動画の最後のコマ


class InkArt:
    """生成した飛沫の動画を、チーム色に塗って使う。"""

    def __init__(self, assets: DecorationAssets) -> None:
        self.assets = assets
        self._splats: dict[tuple[int, Color], Image] = {}

    def splat(self, n: int, color: Color) -> Image:
        key = min(n, _LAST), color
        if key not in self._splats:
            if len(self._splats) > 48:
                self._splats.clear()
            lum = self.assets.splat[key[0]]
            a = np.clip((lum.astype(np.float32) - 22) / 60, 0, 1)
            col = tint(np.maximum(lum, 95), color)
            self._splats[key] = np.dstack([col, a * 255]).astype(np.uint8)
        return self._splats[key]

    def splash(
        self,
        im: Image,
        t: float,
        at: tuple[float, float],
        k: float,
        color: Color,
        life: float,
        right: float = 676,
    ) -> None:
        """縁取りつきの飛沫。床が同じ色でも溶けない。

        right より右へは出さない（端は薄めて消す）。
        """
        if not 0 <= t < life or k <= 0:
            return
        n = 11 + (t / 0.30) ** 0.7 * 44 if t < 0.30 else 55 + (t - 0.30) * 34
        k *= 0.75 + 0.25 * ease(t / 0.18)
        s = cv2.resize(
            self.splat(int(n), color),
            None,
            fx=k,
            fy=k,
            interpolation=cv2.INTER_AREA,
        ).astype(np.uint8)
        s = sticker(s, 0, 5, 6)
        x, y = round(at[0] - s.shape[1] / 2), round(at[1] - s.shape[0] / 2)
        fade = np.clip((right - x - np.arange(s.shape[1])) / 14, 0, 1)
        s[..., 3] = (s[..., 3] * fade[None]).astype(np.uint8)
        over(im, s, x, y, ease((life - t) / 0.3))

    def liquid(
        self, mask: Floats, color: Color, t: float, rim: float = 26
    ) -> Image:
        """0〜1の面を、厚みのあるインクとして塗る（BGRA）。"""
        d = cv2.distanceTransform(
            (mask > 0.5).astype(np.uint8), cv2.DIST_L2, 5
        )
        q = np.clip(d / rim, 0, 1)
        h = cv2.GaussianBlur(
            np.sqrt(1 - (1 - q) ** 2) * rim, (0, 0), 2.2
        ).astype(np.float32)
        gx = cv2.Sobel(h, cv2.CV_32F, 1, 0, ksize=3) / 8
        gy = cv2.Sobel(h, cv2.CV_32F, 0, 1, ksize=3) / 8
        # 体や飛沫と同じ、左上からの光
        light = (0.38 * gx + 0.62 * gy + 0.69) / np.sqrt(gx**2 + gy**2 + 1)
        height, width = mask.shape
        k = 2.1  # 飛沫の中心部だけを広げ、面の中のうねりとして重ねる
        m = np.array(
            [
                [1 / k, 0, 672 - width / k * 0.5],
                [0, 1 / k, 392 - height / k * 0.5 + 10 * np.sin(t)],
            ],
            np.float32,
        )
        grain = cv2.warpAffine(
            np.asarray(self.assets.splat[55]),
            m,
            (width, height),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        ).astype(np.float32)
        grain = grain - cv2.GaussianBlur(grain, (0, 0), 40)
        lum = 78 + 158 * np.clip(light, 0, 1)
        lum = lum + np.clip(grain, -40, 40) * 0.7 * q
        alpha = (mask * 255).astype(np.uint8)
        return np.dstack([tint(lum.clip(0, 255), color), alpha]).astype(
            np.uint8
        )


@lru_cache(8)
def _waves(seed: int) -> Floats:
    r = np.random.default_rng(seed)
    base = np.array([0.011, 0.023, 0.041, 0.067, 0.1])
    return np.stack(
        [
            r.uniform(0.6, 1, 5),
            r.uniform(0, 6.28, 5),
            base * r.uniform(0.8, 1.2, 5),
        ]
    )


def dripping_edge(w: int, t: float, amp: float, seed: int = 3) -> Floats:
    """垂れたインクの下端の凸凹。下へふくらむ側だけを長くする。"""
    a, phase, f = _waves(seed)
    x = np.arange(w)[:, None]
    drift = t * np.array([0.6, -0.9, 0.7, -0.5, 0.4])
    share = np.array([1, 0.9, 0.7, 0.35, 0.15])
    v = (a * np.sin(x * f + phase + drift) * share).sum(1)
    return amp * np.where(v > 0, np.maximum(v, 0) ** 1.5 * 1.1, v * 0.35)
