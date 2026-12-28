"""FFmpeg による録画の部分読み出し。"""

from __future__ import annotations

import io
import math
import subprocess
import sys
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from .errors import DecorationError
from .gate import Gate, OpenGate

Image = NDArray[np.uint8]
Samples = NDArray[np.float32]
Box = tuple[int, int, int, int]  # 左, 上, 右, 下

WIDTH, HEIGHT = 1920, 1080
FULL: Box = (0, 0, WIDTH, HEIGHT)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROBE_TIMEOUT = 60
# 並べて長く読むときに、デコードを専用回路へ任せるか。CPU を使い切っている
# ときに効く。画素が変わらないことは macOS でだけ確かめた
HARDWARE = sys.platform == "darwin"


def run_tool(
    command: list[str], data: bytes | None = None, timeout: float = 600
) -> bytes:
    """完了まで待ち、標準出力を返す。失敗は DecorationError にする。"""
    try:
        done = subprocess.run(
            command,
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            capture_output=True,
            timeout=timeout,
            creationflags=NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DecorationError(f"{command[0]} を実行できません: {exc}") from exc
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").strip()[-600:]
        raise DecorationError(f"{command[0]} が失敗しました: {detail}")
    return done.stdout


def probe(path: Path) -> tuple[float, int, int]:
    """(秒数, 幅, 高さ)。"""
    out = run_tool(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "default=noprint_wrappers=1",
            str(path),
        ],
        timeout=_PROBE_TIMEOUT,
    ).decode()
    values = dict(
        line.split("=", 1) for line in out.splitlines() if "=" in line
    )
    try:
        return (
            float(values["duration"]),
            int(values["width"]),
            int(values["height"]),
        )
    except (KeyError, ValueError) as exc:
        raise DecorationError(f"録画の長さを読めません: {path.name}") from exc


def read_frames(
    path: Path,
    *,
    fps: float,
    start: float = 0.0,
    seconds: float | None = None,
    count: int | None = None,
    box: Box = FULL,
    hwaccel: bool = False,
    threads: int | None = None,
    gate: Gate | None = None,
) -> Generator[Image]:
    """box の範囲を毎秒 fps コマで順に返す（書き換えてよい BGR 画像）。

    threads はデコードのスレッド数。並べて読むときは 1 にすると、全体の
    CPU 時間が減る（画素は変わらない）。
    """
    w, h = box[2] - box[0], box[3] - box[1]
    filters = f"fps={fps}"
    if box != FULL:
        filters += f",crop={w}:{h}:{box[0]}:{box[1]}"
    command = ["ffmpeg", "-v", "error", "-nostdin"]
    command += ["-hwaccel", "auto"] if hwaccel else []
    command += ["-threads", str(threads)] if threads is not None else []
    command += ["-ss", f"{max(0.0, start):.4f}"]
    command += ["-t", f"{seconds:.4f}"] if seconds is not None else []
    command += ["-i", str(path), "-an"]
    command += ["-frames:v", str(count)] if count is not None else []
    command += ["-vf", filters, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    yield from _images(command, (h, w, 3), path, gate or OpenGate())


_PART = 20  # 録画を区切って並べて読むときの、1区間の秒数


def parts(seconds: float) -> list[tuple[float, float | None]]:
    """録画全体を区切った (始まり, 長さ)。最後の区間は末尾まで読む。

    始まりが整数秒なので、毎秒のコマ数が整数なら、区切って読んでも通しで
    読んだときと同じコマになる。
    """
    count = max(1, round(seconds / _PART))
    return [
        (float(i * _PART), None if i == count - 1 else float(_PART))
        for i in range(count)
    ]


SCAN_FPS = {"screen": 12, "hud": 5, "squad": 6}
SQUAD_BAND: Box = (490, 0, 1430, 130)  # 編成アイコンの帯
CAN_SIZE = (960, 540)  # ドリンクの印を探す、縮めた明るさの画像
_MARKS = {0: "screen", 128: "hud", 255: "squad"}  # 印の行の明るさ → 読みの種類


@dataclass(frozen=True)
class ScanFrame:
    """read_scan の1コマ。index は、その種類の中で録画の先頭から数えた番号。"""

    kind: str
    index: int
    image: Image  # screen と hud は全画面、squad は編成アイコンの帯
    small: Image | None = None  # squad だけ。CAN_SIZE の明るさの画像


def read_scan(
    path: Path, start: float, seconds: float | None, gate: Gate
) -> Generator[ScanFrame]:
    """毎秒のコマ数が違う通し読みを、1回のデコードで済ませる。start は整数秒。

    1080行の下に印の行を足し、どの読みのコマかを見分ける。
    """
    x0, y0, x1, y1 = SQUAD_BAND
    w, h = CAN_SIZE
    fps = SCAN_FPS
    graph = (
        # 分ける前に色が変換されないよう、録画の形式のまま渡す。専用回路が返す
        # nv12 は、そのまま切り出すと色がずれるので、yuv420p に並べ直す
        "[0:v]format=yuv420p|yuvj420p|yuv420p10le,split=4[a][b][c][d];"
        f"[a]fps={fps['screen']},format=bgr24,pad=1920:1081:0:0:0x000000[p];"
        f"[b]fps={fps['hud']},format=bgr24,pad=1920:1081:0:0:0x808080[q];"
        f"[c]fps={fps['squad']},scale={w}:{h}:flags=area,format=gray,"
        f"format=bgr24,pad=1920:{h}[top];"
        f"[d]fps={fps['squad']},crop={x1 - x0}:{y1 - y0}:{x0}:{y0},"
        f"format=bgr24,pad=1920:{1081 - h}:0:0:0xffffff[low];"
        "[top][low]vstack[r];[p][q][r]interleave=3[out]"
    )
    command = ["ffmpeg", "-v", "error", "-nostdin"]
    command += ["-hwaccel", "auto"] if HARDWARE else []
    command += ["-threads", "2", "-ss", f"{start:.4f}"]
    command += ["-t", f"{seconds:.4f}"] if seconds is not None else []
    command += ["-i", str(path), "-an", "-filter_complex", graph]
    command += ["-map", "[out]", "-fps_mode", "passthrough"]
    command += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    count = {kind: round(start * rate) for kind, rate in fps.items()}
    frames = _images(command, (HEIGHT + 1, WIDTH, 3), path, gate)
    for f in frames:
        kind = _MARKS[int(f[-1, -1, 0])]
        index = count[kind]
        count[kind] += 1
        if kind != "squad":
            yield ScanFrame(kind, index, f[:HEIGHT])
            continue
        band = f[h : h + y1 - y0, : x1 - x0].copy()
        yield ScanFrame(kind, index, band, f[:h, :w, 0].copy())


def _images(
    command: list[str], shape: tuple[int, ...], path: Path, gate: Gate
) -> Generator[Image]:
    size = math.prod(shape)
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    assert isinstance(process.stdout, io.BufferedReader)
    finished = False
    try:
        while True:
            gate.wait()
            image = np.empty(size, np.uint8)
            if process.stdout.readinto(image.data) < size:
                break
            yield image.reshape(shape)
        finished = True
    finally:
        process.stdout.close()
        if not finished:
            process.kill()
        code = process.wait()
    if code:
        raise DecorationError(f"録画を読めませんでした: {path.name}")


def read_gray(
    path: Path,
    *,
    start: float,
    seconds: float,
    filters: str,
    size: tuple[int, int],
    gate: Gate,
) -> Generator[Image]:
    """filters を通した明るさだけの画像を順に返す。size は (幅, 高さ)。"""
    command = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2"]
    command += ["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}"]
    command += ["-i", str(path), "-an", "-vf", f"{filters},format=gray"]
    yield from _images(
        [*command, "-f", "rawvideo", "-"], (size[1], size[0]), path, gate
    )


SAMPLE_RATE = 48000


def read_audio(path: Path, start: float, seconds: float) -> Samples:
    """48kHz・ステレオの波形。"""
    data = run_tool(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            str(start),
            "-i",
            str(path),
            "-t",
            str(seconds),
            "-af",
            "aresample=async=1:first_pts=0",
            "-f",
            "f32le",
            "-ac",
            "2",
            "-ar",
            str(SAMPLE_RATE),
            "-",
        ]
    )
    return np.frombuffer(data, np.float32).reshape(-1, 2).copy()
