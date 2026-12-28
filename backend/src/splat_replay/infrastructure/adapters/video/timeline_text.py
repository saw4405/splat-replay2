"""FFmpeg の文字フィルターに依存しないテキスト画像生成。"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from splat_replay.domain.models.editing_timeline import TextStyle


def render_text_image(text: str, style: TextStyle, target: Path) -> None:
    """指定のフォントと装飾を持つ透過 PNG を作る。"""
    if not text:
        raise ValueError("空のテキストは描画できません")
    font_names = (
        [style.font_family]
        if style.font_family != "sans-serif"
        else [
            "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "C:/Windows/Fonts/meiryo.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    font = None
    for name in font_names:
        try:
            font = ImageFont.truetype(name, style.font_size)
            break
        except OSError:
            continue
    if font is None:
        raise ValueError(f"フォントが見つかりません: {style.font_family}")
    probe = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(probe)
    left, top, right, bottom = draw.multiline_textbbox(
        (0, 0),
        text,
        font=font,
        stroke_width=style.outline_width,
        align="center",
    )
    width, height = math.ceil(right - left), math.ceil(bottom - top)
    if width <= 0 or height <= 0 or width > 7680 or height > 7680:
        raise ValueError("テキスト画像のサイズが範囲外です")
    background = (
        (0, 0, 0, 0)
        if style.background_color == "transparent"
        else style.background_color
    )
    image = Image.new("RGBA", (width, height), background)
    ImageDraw.Draw(image).multiline_text(
        (-left, -top),
        text,
        font=font,
        fill=style.color,
        stroke_width=style.outline_width,
        stroke_fill=style.outline_color,
        align="center",
    )
    image.save(target)
