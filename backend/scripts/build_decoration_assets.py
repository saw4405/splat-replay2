"""試作の素材を、アプリの保存先に置く素材一式へまとめる（中身は加工しない。読みやすい形に並べ直すだけ）

使い方: backend/.venv/bin/python backend/scripts/build_decoration_assets.py [置き場所]
省略時の置き場所: ~/Library/Application Support/io.github.saw4405.splatreplay/decoration-assets
素材を作り直したら、もう一度実行する。書き終えるまで manifest.json を置かないので、途中の一式がアプリに使われることはない。
効果音（effects）は小森平と Kenney（CC0）の素材と、生成した飛沫の動画の音。小森平はアプリへの組み込みはできるが、素材そのものの再配布はできないので、リポジトリには入れない。
"""

import json
import shutil
import subprocess as sp
import sys
from pathlib import Path

import cv2
import numpy as np

# 原本は配布できない素材を含むので git 管理外（ルートの .gitignore で除外）
P = Path(__file__).resolve().parents[1] / "decoration-sources"
S, HUD = P / "somaru", P / "hud"
DRINK, SE = P / "drink", P / "se/raw"
SWIFT = Path(__file__).resolve().with_name("decoration_cutout.swift")
# 効果音ラボの5音は、動画に効果音を入れるアプリの標準素材にできないので置き換えた（2026-12-27）。右の注は置き換え前の音
EFFECTS = {
    "impact": "komori/arms01/game_explosion2.mp3",  # doon1
    "sparkle": "komori/game01/coin07.mp3",  # kira2
    "revive": "komori/game01/coin08.mp3",  # kira1
    "sad": "komori/game01/cat_like1a.mp3",  # cute-sad1
    "tick": "kenney/interface/x/Audio/select_005.ogg",  # cursor1。CC0
}
SR = 48000


def pcm(path: Path) -> np.ndarray:
    b = sp.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            "0",
            "-i",
            str(path),
            "-af",
            "aresample=async=1:first_pts=0",
            "-f",
            "f32le",
            "-ac",
            "2",
            "-ar",
            str(SR),
            "-",
        ],
        stdout=sp.PIPE,
        check=True,
    ).stdout
    return np.frombuffer(b, np.float32).reshape(-1, 2)


def voices(dst: Path) -> None:
    lines = json.loads(
        (S / "data/voice_bank.json").read_text(encoding="utf-8")
    )["lines"]
    text = json.loads((S / "data/voice_pick.json").read_text(encoding="utf-8"))
    rows, waves, at = [], [], 0
    for cue, ln in lines.items():
        for i, v in enumerate(ln["variants"]):
            name = f"{cue}_{i}"
            wav = S / f"assets/voice/{name}.wav"
            if not wav.exists():
                continue
            x = pcm(wav)[:, 0]
            rules = [set(r) for r in (v.get("rule"), ln.get("rule")) if r]
            when = v.get("when")
            rows.append(
                {
                    "name": name,
                    "cue": v.get("on", cue),
                    "text": text[name]["text"],
                    "start": at,
                    "length": len(x),
                    "rules": sorted(set.intersection(*rules))
                    if rules
                    else None,
                    "conditions": when
                    if isinstance(when, list)
                    else [when]
                    if when
                    else [],
                }
            )
            waves.append(x)
            at += len(x)
    np.save(dst / "voices.npy", np.concatenate(waves))
    (dst / "voices.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def scenes(dst: Path) -> None:
    """登場・リザルトのソマルと、人物の切り抜き（macOS の前景抽出。配布版から使えるよう、実行ファイルにしておく）"""
    for n in (
        "ring",
        "gape",
        "full",
        "proud",
        "wow",
        "news",
        "stamp",
        "fight",
        "medal",
        "shark",
        "camera",
        "clerk",
        "point",
    ):
        shutil.copy(P / f"pose/{n}.png", dst / f"pose_{n}.png")
    for n, name in (
        ("eye2b", "eye"),
        ("glass", "glass"),
        ("gift_b", "gift"),
        ("coaster", "coaster"),
        ("crayon", "crayon"),
    ):  # サムネイルの土台
        shutil.copy(P / f"thumb/{n}.png", dst / f"thumb_{name}.png")
    sp.run(
        [
            "swiftc",
            "-O",
            "-target",
            "arm64-apple-macos14.0",
            str(SWIFT),
            "-o",
            str(dst / "cutout"),
        ],
        check=True,
    )


def main() -> None:
    dst = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path.home()
        / "Library/Application Support/io.github.saw4405.splatreplay/decoration-assets"
    )
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "manifest.json").unlink(missing_ok=True)
    sp.run(
        ["cp", "-c", str(S / "assets/cham.npy"), str(dst / "character.npy")],
        check=True,
    )
    c, splat = cv2.VideoCapture(str(S / "assets/splat_raw.mp4")), []
    while (r := c.read())[0]:
        splat.append(r[1].mean(2).astype(np.uint8))
    np.save(dst / "splat.npy", np.stack(splat))
    shutil.copy(S / "assets/fonts/DelaGothicOne-Regular.ttf", dst / "font.ttf")
    for n in ("fall", "ko_a", "rise", "stand"):
        shutil.copy(S / f"assets/knockout/{n}.png", dst / f"knockout_{n}.png")
    for n in ("templates", "templates_rules", "templates_map"):
        shutil.copy(S / f"assets/{n}.npz", dst / f"{n}.npz")
    shutil.copy(HUD / "hud.npz", dst / "templates_hud.npz")
    shutil.copy(HUD / "causes.npz", dst / "death_causes.npz")
    sounds = {n: pcm(SE / p) for n, p in EFFECTS.items()}
    sounds |= {
        n: pcm(P / f"se/drink/{n}.mp3")
        for n in ("open_can_of_soda", "powerup02", "flapping_wings")
    }
    sounds |= {
        n: pcm(P / f"se/special/{n}.mp3") for n in ("powerup10", "launcher6")
    }
    # 実物のカメラの録音（CC0）。https://bigsoundbank.com/triggering-camera-s0307.html
    sounds["shutter"] = pcm(P / "se/photo/shutter.wav")
    sounds["splat"] = pcm(P / "splat_concept.mp4")
    np.savez(dst / "effects.npz", **sounds)
    # イカとタコの体の形と時計の板。ランプの輪郭を録画から起こすときの型
    shutil.copy(P / "lamps.npz", dst / "lamps.npz")
    scenes(dst)
    for src, name in (
        ("mark-can", "mark_can"),
        ("mark-chevron", "mark_chevron"),
        ("wingpair", "wing_up"),
        ("wingdown", "wing_down"),
        ("wingink_up", "wing_ink_up"),
        ("wingink_down", "wing_ink_down"),
        ("wingfour_up", "wing_four_up"),
        ("wingfour_down", "wing_four_down"),
        ("wingarmor_up", "wing_armor_up"),
        ("wingarmor_down", "wing_armor_down"),
    ):
        shutil.copy(DRINK / f"{src}.png", dst / f"{name}.png")
    shutil.copy(P / "standing/tank.png", dst / "tank.png")
    voices(dst)
    (dst / "manifest.json").write_text(
        json.dumps({"version": 4}), encoding="utf-8"
    )
    sp.run(["du", "-sh", str(dst)], check=True)


if __name__ == "__main__":
    main()
