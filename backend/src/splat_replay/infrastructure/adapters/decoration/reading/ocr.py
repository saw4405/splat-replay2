"""Tesseract で日本語の1行を読む。"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import cv2

from ..media import NO_WINDOW
from .matching import Image

# 形が似ていて読み違えやすい字の組
_ALIKE = (
    "ンソリゾ シツジヅ クワタ9ダグ2ゥウ ロ0ガ口 ラうフ5ブづ ホ市木高 "
    "ハルパバ ナサヤ アァ7マ ュコユ イィ/ ヒビE Z2乙"
).split()


def plain(s: str) -> str:
    """濁点・長音・小さい字の違いは読み違えやすいので、そろえて比べる。"""
    s = "".join(
        c
        for c in unicodedata.normalize("NFD", s)
        if not unicodedata.combining(c)
    )
    s = re.sub(r"[-ー一―_・.,、。'’:/「」『』*\s]", "", s)
    small = str.maketrans("ッャュョァィゥェォ", "ツヤユヨアイウエオ")
    return s.translate(small).upper()


_PAIRS = {(plain(a), plain(b)) for g in _ALIKE for a in g for b in g}


def distance(a: str, b: str) -> float:
    d = [float(j) for j in range(len(b) + 1)]
    for i, x in enumerate(a):
        n = [i + 1.0]
        for j, y in enumerate(b):
            change = 0 if x == y else 0.35 if (x, y) in _PAIRS else 1
            n.append(min(d[j] + change, d[j + 1] + 1, n[j] + 1))
        d = n
    return d[-1]


def read_line(im: Image) -> str:
    """白地に黒の1行。文字認識が無ければ空。"""
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "text.png"
        cv2.imwrite(str(source), im)
        try:
            return subprocess.run(
                ["tesseract", str(source), "-", "-l", "jpn", "--psm", "7"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=os.environ | {"OMP_THREAD_LIMIT": "1"},
                timeout=30,
                creationflags=NO_WINDOW,
                check=False,
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
