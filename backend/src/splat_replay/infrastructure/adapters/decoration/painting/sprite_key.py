"""緑背景の絵を、着色できる透過の絵に変える。"""

from __future__ import annotations

import cv2
import numpy as np

from .compositing import Image


def cut_out(f: Image) -> tuple[Image, Image, Image]:
    """(色, 透過, 目や口など元の色を残す度合い)。"""
    b, g, r = (f[..., i].astype(np.float32) for i in range(3))
    # 背景は緑だけが突出する。白い体では g≒max(r,b)
    ratio = (g - np.maximum(r, b)) / np.maximum(
        cv2.GaussianBlur(g, (0, 0), 3), 40
    )
    alpha = np.clip((0.40 - ratio) / 0.28, 0, 1)
    n, lab, st, _ = cv2.connectedComponentsWithStats(
        (alpha > 0.3).astype(np.uint8)
    )
    largest = 1 + int(np.argmax(st[1:, 4]))
    big = np.isin(
        lab, [i for i in range(1, n) if st[i, 4] > 1500 or i == largest]
    )
    alpha *= cv2.dilate(big.astype(np.uint8), np.ones((3, 3), np.uint8))
    rgb = np.dstack([b, np.minimum(g, np.maximum(r, b)), r])
    mx, mn = rgb.max(2), rgb.min(2)
    sat = (mx - mn) / np.maximum(mx, 1)
    keep = np.clip((sat - 0.28) / 0.2, 0, 1) * np.clip((mx - 40) / 60, 0, 1)
    keep = cv2.GaussianBlur(keep, (0, 0), 1.0)
    return (
        rgb.astype(np.uint8),
        (alpha * 255).astype(np.uint8),
        (keep * 255).astype(np.uint8),
    )
