"""生成した絵のソマル。体とインクだけをチーム色にする。"""

from __future__ import annotations

import cv2
import numpy as np

from ..assets import DecorationAssets
from .compositing import Color, Image, sticker, tint
from .sprite_key import cut_out

_Eye = tuple[int, int, int, int]
# 目の囲み（中心x, 中心y, 半径x, 半径y。一辺700の座標）。白目を白いまま残す
_EYES: dict[str, tuple[_Eye, ...]] = {
    "point": ((232, 287, 68, 54), (425, 278, 38, 46)),
    "proud": ((338, 155, 46, 44), (472, 188, 34, 38)),
    "wow": ((290, 210, 88, 80), (487, 162, 52, 60)),
    "gape": ((291, 188, 66, 64), (451, 161, 32, 50)),
    "full": ((256, 222, 70, 50), (475, 215, 50, 43)),
    "news": ((331, 207, 48, 42), (473, 238, 34, 46)),
    "stamp": ((336, 153, 50, 42), (478, 178, 34, 42)),
    "fight": ((244, 252, 68, 64), (470, 258, 56, 64)),
    "shark": ((390, 135, 32, 38), (490, 158, 24, 34), (150, 345, 78, 72)),
    "camera": ((285, 212, 38, 58), (450, 225, 64, 58)),
    "clerk": ((290, 285, 60, 50), (464, 310, 38, 50)),
}
# 大きく出すと頬の塗り残しが見える絵の、狭い囲み
_CLOSE_UP: dict[str, tuple[_Eye, ...]] = {
    "wow": ((278, 204, 76, 66), (494, 156, 42, 50))
}
# 紙と涙など、染めない範囲（一辺700の座標）
_KEEP: dict[str, tuple[tuple[tuple[int, int], ...], ...]] = {
    "news": (
        ((97, 68), (198, 25), (240, 222), (190, 235), (183, 185), (150, 170)),
        (
            (392, 420),
            (488, 362),
            (520, 395),
            (512, 440),
            (470, 455),
            (440, 480),
            (445, 515),
            (470, 530),
            (462, 550),
            (435, 545),
        ),
    ),
    "fight": (
        ((192, 290), (232, 296), (226, 322), (192, 318)),
        ((478, 308), (512, 306), (510, 336), (482, 334)),
    ),
    "camera": (
        (
            (140, 215),
            (262, 215),
            (270, 300),
            (300, 340),
            (372, 375),
            (372, 485),
            (305, 485),
            (300, 425),
            (245, 490),
            (240, 535),
            (130, 530),
            (130, 400),
            (185, 395),
            (190, 330),
            (140, 300),
        ),
    ),
}


def draw_pose(
    assets: DecorationAssets,
    name: str,
    color: Color,
    height: int,
    *,
    flip: bool = False,
    rim: bool = True,
    close_up: bool = False,
) -> Image:
    """目・舌・メダルは元の色のまま残す。rim は縁取りを付けるか。"""
    rgb, alpha, keep = cut_out(assets.image(f"pose_{name}"))
    lum = rgb.mean(2)
    g = rgb.shape[0] / 700
    for polygon in _KEEP.get(name, ()):
        pts = (np.array(polygon) * g).round().astype(np.int32)
        cv2.fillPoly(keep, [pts], (255,))
    kept = keep.astype(np.float32) / 255
    eyes = (_CLOSE_UP if close_up else {}).get(name) or _EYES.get(name)
    if eyes:  # 白目は体より青みがある
        soft = cv2.GaussianBlur(rgb, (0, 0), 1.5).astype(int)
        near = np.zeros(lum.shape, np.uint8)
        for x, y, rx, ry in eyes:
            at, size = (
                (round(x * g), round(y * g)),
                (round(rx * g), round(ry * g)),
            )
            cv2.ellipse(near, at, size, 0, 0, 360, (1,), -1)
        cool = soft[..., 0] - soft[..., 2] > -23
        white = near * (cool & (lum.astype(np.uint8) > 120)).astype(np.uint8)
        white = cv2.morphologyEx(
            white, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8)
        )
        white = cv2.morphologyEx(
            white,
            cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)),
        )
        edge = cv2.GaussianBlur(white.astype(np.float32), (0, 0), 1.4)
        kept = np.maximum(kept, edge)
    if name != "ring":
        kept = np.maximum(kept, np.clip((70 - np.floor(lum)) / 30, 0, 1))
    k = kept[..., None]
    body = tint(np.clip(np.floor(lum) * 1.03, 0, 255), color)
    out = np.dstack([body * (1 - k) + rgb * k, alpha])
    out = out.clip(0, 255).astype(np.uint8)
    ys, xs = np.where(alpha > 40)
    out = out[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    r = height / out.shape[0]
    out = cv2.resize(
        out,
        None,
        fx=r,
        fy=r,
        interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_CUBIC,
    ).astype(np.uint8)
    if flip:
        out = out[:, ::-1].copy()
    return sticker(out, 0, 7, 14) if rim else out
