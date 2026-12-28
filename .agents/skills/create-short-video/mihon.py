"""デザインの幅の見本。5試合の問いと答えを、共通部品だけで1枚ずつ作る（動画にはしない）"""
from __future__ import annotations

import json
import subprocess as sp
import sys
from pathlib import Path

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / ".agents/skills/create-short-video/kit"))
import kit as K  # noqa: E402
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

OUT = REPO / "backend/outputs/short-design-mihon"
REC = Path.home() / "Library/Application Support/io.github.saw4405.splatreplay/videos/retained/recorded"
D = K.SOMARU / "data"


def shot(rec: str, t: float) -> np.ndarray:
    f = next(REC.glob(f"{rec}*.mkv"))
    b = sp.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(f), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=sp.PIPE, check=True).stdout
    return np.frombuffer(b, np.uint8).reshape(1080, 1920, 3)


def team(name: str) -> tuple:
    d = json.loads((D / name).read_text(encoding="utf-8"))
    return tuple(d["us"]), tuple(d["them"])


def zenmetsu():
    """筆跡。本編 v4 と同じ組み立て"""
    us, them = team("rules/nawabari_1031_2219.json")
    a = K.stage(shot("20261031_221937", 80.94), dim=1)
    K.blot(a, 40, 1370, 0.74, them)
    K.blot(a, 270, 1560, 0.66, us)
    K.put(a, K.headline((("9秒後", 176, "key"), ("どっちが", 196, "two"), ("全滅？", 290, "two")), us, them), 540, 560)
    K.put(a, K.character("ask", us, them, k=1.4), 232, 1240)
    b = K.stage(shot("20261031_221937", 91.5), 1.66, 1017, rest=us)
    K.blot(b, 540, 1065, 0.66, us)
    K.put(b, K.headline((("相手4人を", 112, "us"), ("3秒で", 170, "us"), ("ひとりで", 128, "us")), us, them), 540, 425)
    K.put(b, K.character("joy", us, them, 1.0, k=1.2), 540, 1070)
    return a, b


def gyakuten():
    """斜めの帯。数字が主役、文字は左寄せ、ソマルは右下から乗り出す"""
    us, them = team("tower.json")
    a = K.stage(shot("20261216_224101", 91.7), dim=0.8)
    K.put(a, K.headline((("21差", 330, "key"), ("ひっくり", 176, "two"), ("返せる？", 176, "two")), us, them, "slant", 0.22, align="left"), 505, 920)
    K.blot(a, 1010, 1700, 0.95, them)
    K.put(a, K.character("tense", us, them, 0.22, True, 1.4), 850, 1540)
    b = K.stage(shot("20261216_224101", 101.2), 1.78, 985)
    K.blot(b, 760, 1450, 1.1, us)
    K.put(b, K.headline((("21差から", 150, "key"), ("逆転！", 330, "us")), us, them, "slant", align="left"), 520, 960)
    K.put(b, K.character("joy", us, them, 1.0, True, 1.4), 760, 1450)
    return a, b


def tomerareru():
    """破ったテープ。負けた試合。見出しは画面の下、ソマルは見出しの上に座る。答えは相手の色"""
    us, them = team("unseen_1114_1433.json")
    a = K.stage(shot("20261114_143322", 128), dim=0.55, cx=800)
    q = K.put(a, K.headline((("相手のこり12", 128, "them"), ("止められる？", 150, "key")), us, them, "tape"), 540, 1330)
    K.put(a, K.character("tense", us, them, 0.35, k=1.0), 800, q[1] - 55)
    b = K.stage(shot("20261114_143322", 136.5), dim=0.75)
    K.put(b, K.headline((("止められず", 190, "them"), ("つぎは止める", 120, "us")), us, them, "tape"), 540, 1330)
    K.put(b, K.character("sad", us, them, 0.12, k=1.25), 540, 930)
    return a, b


def encho():
    """両向きの矢印。押し合いを1本の帯で見せる。相手が黄色なので、数字の色は白へ替わる"""
    us, them = team("unseen_1111_2220.json")
    a = K.stage(shot("20261111_222044", 334.5), 1.42, dim=0.45, rest=us)
    K.put(a, K.headline((("延長！", 150, "key"), ("守りきれる？", 146, "two")), us, them, "arrow", 0.62), 540, 690)
    K.put(a, K.character("tense", us, them, 0.6, k=0.85), 170, 1330)
    K.blot(a, 1010, 1480, 0.7, them)
    b = K.stage(shot("20261111_222044", 336.8), 1.42, dim=0.2, rest=us)
    K.blot(b, 540, 1200, 1.1, us)
    K.put(b, K.headline((("守りきった！", 172, "us"),), us, them, "arrow"), 540, 660)
    K.put(b, K.character("joy", us, them, 1.0, k=1.3), 540, 1200)
    return a, b


def nannin():
    """リボン。軽いノリの数当て。中央の1語だけを巨大に。ソマルは足元に小さく"""
    us, them = team("rules/area_1202_2229.json")
    a = K.stage(shot("20261202_222920", 71.0), cx=1010, dim=0.75)
    K.put(a, K.headline((("ここから5秒", 124, "us"), ("何人？", 262, "key")), us, them, "ribbon"), 540, 770)
    K.put(a, K.character("ask", us, them, flip=True, k=0.8), 860, 1240)
    b = K.stage(shot("20261202_222920", 76.6), cx=960, dim=0.15)
    K.put(b, K.headline((("5秒で", 150, "us"), ("3人！", 290, "key")), us, them, "ribbon"), 540, 790)
    K.blot(b, 830, 1300, 0.7, us)
    K.put(b, K.character("glad", us, them, 1.0, True, 1.0), 830, 1290)
    return a, b


SCENES = (("全滅", "筆跡・上・ソマルは左下", zenmetsu), ("逆転", "斜めの帯・左寄せ・数字が主役", gyakuten), ("負け", "破ったテープ・下・相手の色で終わる", tomerareru), ("延長", "両向きの矢印・中央・数字は白", encho), ("連続撃破", "リボン・中央に巨大な1語", nannin))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    w, h, g = 400, 711, 22
    sheet = np.full((2 * h + 200, 5 * (w + g) + g, 3), 246, np.uint8)
    small = np.full((390 + 2 * 14, 5 * (219 + 14) + 14, 3), 20, np.uint8)
    for i, (n, _, fn) in enumerate(SCENES):
        for j, im in enumerate(fn()):
            cv2.imwrite(str(OUT / f"{i + 1}-{('toi', 'kotae')[j]}.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, 88])
            x, y = g + i * (w + g), 110 + j * (h + 60)
            sheet[y:y + h, x:x + w] = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA)
            if j == 0:
                small[14:404, 14 + i * 233:14 + i * 233 + 219] = cv2.resize(im, (219, 390), interpolation=cv2.INTER_AREA)
    im = Image.fromarray(sheet[..., ::-1])
    d = ImageDraw.Draw(im)
    for i, (n, s, _) in enumerate(SCENES):
        x = g + i * (w + g)
        d.text((x, 40), n, font=K.font(38), fill=(20, 20, 24), anchor="lm")
        d.text((x, 84), s, font=K.font(20), fill=(90, 90, 98), anchor="lm")
        d.text((x, 110 + h + 30), "答え", font=K.font(24), fill=(20, 20, 24), anchor="lm")
    im.save(OUT / "mihon.jpg", quality=88)
    cv2.imwrite(str(OUT / "ichiran.png"), small)


if __name__ == "__main__":
    main()
