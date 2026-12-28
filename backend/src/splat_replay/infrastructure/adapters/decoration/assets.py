"""演出の素材一式。リポジトリと配布物には入れず、アプリの保存先に置く。"""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import ImageFont

from splat_replay.domain.services.match_commentary import VoiceLine

SAMPLE_RATE = 48000
_VERSION = 4

Image = NDArray[np.uint8]
Samples = NDArray[np.float32]


class DecorationAssets:
    """素材を必要になったときに読み、プロセス内で使い回す。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}

    def is_ready(self) -> bool:
        """素材がすべて書き終わっているか。"""
        try:
            manifest = json.loads(
                (self.root / "manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return False
        return isinstance(manifest, dict) and (
            manifest.get("version") == _VERSION
        )

    @cached_property
    def character(self) -> Image:
        """ソマルの原画。コマ × 高さ × 幅 × (BGR・透過・元の色を残す度合い)。"""
        return np.load(self.root / "character.npy", mmap_mode="r")

    @cached_property
    def splat(self) -> Image:
        return np.load(self.root / "splat.npy", mmap_mode="r")

    def image(self, name: str) -> Image:
        """生成した絵（BGR）。"mark_" で始まる見本だけは、明るさ1枚。"""
        gray = name.startswith("mark_")
        mode = cv2.IMREAD_GRAYSCALE if gray else cv2.IMREAD_COLOR
        image = cv2.imread(str(self.root / f"{name}.png"), mode)
        if image is None:
            raise FileNotFoundError(f"演出の絵がありません: {name}")
        return image.astype(np.uint8)

    def font(self, size: int) -> ImageFont.FreeTypeFont:
        if size not in self._fonts:
            self._fonts[size] = ImageFont.truetype(
                str(self.root / "font.ttf"), size
            )
        return self._fonts[size]

    def templates(self, *names: str) -> dict[str, NDArray[np.generic]]:
        """画面の読み取りに使う見本。同じ名前は後の一式を使う。"""
        out: dict[str, NDArray[np.generic]] = {}
        for name in names:
            with np.load(self.root / f"{name}.npz") as loaded:
                out |= {key: loaded[key] for key in loaded.files}
        return out

    @cached_property
    def effects(self) -> dict[str, Samples]:
        with np.load(self.root / "effects.npz") as loaded:
            return {key: loaded[key] for key in loaded.files}

    @cached_property
    def _voice_rows(self) -> list[dict[str, Any]]:
        return json.loads(
            (self.root / "voices.json").read_text(encoding="utf-8")
        )

    @cached_property
    def voice_lines(self) -> list[VoiceLine]:
        return [
            VoiceLine(
                name=row["name"],
                cue=row["cue"],
                text=row["text"],
                seconds=row["length"] / SAMPLE_RATE,
                rules=(
                    None if row["rules"] is None else frozenset(row["rules"])
                ),
                conditions=tuple(
                    {key: (low, high) for key, (low, high) in when.items()}
                    for when in row["conditions"]
                ),
            )
            for row in self._voice_rows
        ]

    @cached_property
    def _voice_spans(self) -> dict[str, tuple[int, int]]:
        return {
            row["name"]: (row["start"], row["length"])
            for row in self._voice_rows
        }

    @cached_property
    def _voice_samples(self) -> Samples:
        return np.load(self.root / "voices.npy", mmap_mode="r")

    def voice(self, name: str) -> Samples:
        start, length = self._voice_spans[name]
        return np.asarray(self._voice_samples[start : start + length])
