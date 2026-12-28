"""登場シーン。全員のブキ名のあと、主役と因縁の相手の名札が大きくなる。"""

from __future__ import annotations

import cv2
import numpy as np

from ..props import FOE_SEATS, SpawnPlan
from .compositing import Color, Image, back, ease, over, pop, sticker
from .headline import Role, Row
from .stage import Stage

# 味方の枠ごとの (体の中心x, 頭の上y, 足元y)
_ALLY_SEATS = (
    (1540, 330, 700),
    (1250, 350, 760),
    (900, 215, 665),
    (435, 215, 700),
)
# 試合の表示に替わる時刻から見た、味方の登場と相手への切り替わり
_IN, _SWAP = -6.8, -3.3
_SMALL = (46, 380)  # 小さい名札の、文字の高さと最大の幅
_LARGE = (78, 640)


class SpawnPainter:
    def __init__(self, stage: Stage, plan: SpawnPlan) -> None:
        self.stage = stage
        self.plan = plan

    def paint(self, im: Image, t: float) -> None:
        v = t - self.plan.at
        if not _IN <= v < 0:
            return
        # 表示の約0.13秒前に試合の画面へ替わるので、その前に消し切る
        out = ease((v + 0.33) / 0.17)
        if out >= 1:
            return
        base = im.copy() if out > 0 else None
        self._draw(im, v)
        if base is not None:
            cv2.addWeighted(base, out, im, 1 - out, 0, im)

    def _draw(self, im: Image, v: float) -> None:
        story, rival = self.stage.story, self.plan.rival
        if v < _SWAP:
            self._team(
                im,
                v - _IN - 1.45,
                _SWAP - v,
                story.us,
                _ALLY_SEATS,
                "us",
                (3, 2, 1, 0),
                story.own_slot,
                (("主役", 78, "key"),),
            )
            return
        rows: tuple[Row, ...] = ()
        if rival:
            rows = ((f"このあと{rival.total}回ぶつかる！", 62, "key"),)
        self._team(
            im,
            v - _SWAP - 1.2,
            -v,
            story.them,
            FOE_SEATS,
            "them",
            (0, 1, 2, 3),
            rival.slot if rival else None,
            rows,
        )

    def _team(
        self,
        im: Image,
        u: float,
        left: float,
        names: tuple[str | None, ...],
        seats: tuple[tuple[int, int, int], ...],
        role: Role,
        order: tuple[int, ...],
        star: int | None,
        title: tuple[Row, ...],
    ) -> None:
        """u は最初の名札が出てからの秒。star の名札だけ、あとで大きくする。"""
        s = self.stage
        color = s.us if role == "us" else s.them
        up = u - 3 * 0.1 - 0.3
        if star is not None and names[star] and up > 0:
            self._halo(im, *seats[star], color, up)
        tops = s.once(
            ("tops", role), lambda: self._tops(names, seats, role, star)
        )
        turns = sorted(enumerate(order), key=lambda q: q[1] == star)
        for i, slot in turns:  # 主役の名札をいちばん手前に
            age, name = u - i * 0.1, names[slot]
            if age <= 0 or not name:
                continue
            x = seats[slot][0]
            hot = slot == star and up > 0
            rows = (*(title if hot else ()), (name, 100, role))
            z = self._tag(rows, *(_LARGE if hot else _SMALL))
            y = 1062 - z.shape[0] if hot else tops[slot]
            if not hot:
                s.splat_at(im, age, x, y + 30, 0.36, color, 0.6)
            at = min(max(12, x - z.shape[1] / 2), 1908 - z.shape[1])
            pop(im, z, at, y, up if hot else age, left + 0.3)

    def _tag(self, rows: tuple[Row, ...], tall: int, wide: float) -> Image:
        # 文字の大きさは最後の行（ブキ名）にそろえる
        return self.stage.tag(rows, tall, wide)

    def _tops(
        self,
        names: tuple[str | None, ...],
        seats: tuple[tuple[int, int, int], ...],
        role: Role,
        star: int | None,
    ) -> dict[int, int]:
        """小さい名札の高さ。横に重なる相手がいたら、下の段へ逃がす。

        あとで大きくなる名札は初めから下の段に置き、隣を隠さない。
        """
        out: dict[int, int] = {}
        used: list[tuple[float, bool]] = []
        for i in sorted(range(4), key=lambda i: seats[i][0]):
            name = names[i]
            if not name:
                continue
            w = self._tag(((name, 100, role),), *_SMALL).shape[1]
            a = max(12.0, seats[i][0] - w / 2)
            low = i == star or any(
                a < right + 8 and not below for right, below in used
            )
            used.append((a + w, low))
            out[i] = 836 if low else 762
        return out

    def _halo(
        self, im: Image, cx: int, top: int, foot: int, color: Color, u: float
    ) -> None:
        """足元で渦を巻くインク。奥側は、体の幅だけ抜いて後ろに見せる。"""
        k = max(0.05, back(u / 0.32))
        ring = self.stage.pose("ring", color, 620, rim=False)
        z = cv2.resize(
            ring,
            (round(560 * k), round(235 * k)),
            interpolation=cv2.INTER_AREA,
        ).astype(np.uint8)
        z = sticker(z, 0, 4, 8)
        h, w = z.shape[:2]
        x = np.abs(np.arange(w, dtype=np.float32) - w / 2)
        far = np.clip((h * 0.42 - np.arange(h, dtype=np.float32)) / 8, 0, 1)
        body = np.clip((105 - x) / 14, 0, 1)
        z[..., 3] = (z[..., 3] * (1 - far[:, None] * body[None])).astype(
            np.uint8
        )
        over(im, z, cx - w / 2, foot + 34 - h * 0.55)
