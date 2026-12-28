"""射出まで並べる全試合の映像を、動画1本につき1回だけ作る。

全試合で同じ「ルール画面の白が明ける時刻」を目印にして、登場から GO! までを
そろえる。
"""

from __future__ import annotations

import json
import os
import statistics
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from splat_replay.application.interfaces.match_decoration import Lineup

from .errors import DecorationError
from .gate import Gate
from .media import HARDWARE, read_gray, run_tool
from .painting.lineup import (
    GO_AFTER,
    OPEN,
    SHEET_FPS,
    LineupPlan,
    cell,
    columns,
)

_HEAD = 21.0  # 録画の先頭から読む秒数。いちばん遅い白でも GO! まで入る
_LATEST = _HEAD - GO_AFTER - OPEN - 0.5
_CARD = 1.9  # 白が明ける前の、ルール画面が白くなり始めるまで
_READERS = 4
_SHEET, _INFO = "sheet.mp4", "info.json"
_COLORS = (
    "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
)


def _encode(output: Path, crf: int) -> list[str]:
    command = ["-an", "-c:v", "libx264", "-preset", "veryfast"]
    command += ["-crf", str(crf), "-g", str(SHEET_FPS), "-threads", "2"]
    return [*command, "-pix_fmt", "yuv420p", str(output)]


def _shrink(
    source: Path, size: tuple[int, int], output: Path, gate: Gate
) -> float | None:
    """1試合の開幕を小さくする。返すのは白の時刻。見えなければ None。"""
    gate.wait()
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    command += ["-hwaccel", "auto"] if HARDWARE else []
    command += ["-threads", "2", "-t", str(_HEAD), "-i", str(source)]
    # ゆっくり流す区間があるので、並びより細かい刻みで残す
    filters = f"fps=60,scale={size[0]}:{size[1]}:flags=area,{_COLORS}"
    run_tool([*command, "-vf", filters, *_encode(output, 14)])
    return _white(output, gate)


def _white(tile: Path, gate: Gate) -> float | None:
    """最初に画面全体が白くなり、それが明ける時刻。GO! の光と間違えない。"""
    last: int | None = None
    frames = read_gray(
        tile,
        start=0.0,
        seconds=_LATEST,
        filters="fps=60,scale=96:54:flags=area",
        size=(96, 54),
        gate=gate,
    )
    for i, f in enumerate(frames):
        if f.min() > 235:
            last = i
        elif last is not None:
            break
    return None if last is None else last / 60


def _tile_up(
    tiles: Sequence[Path], whites: Sequence[float], output: Path
) -> float:
    """白をそろえて1枚に並べる。返すのは、並びの中の白の時刻。

    録画の始まりが遅い試合は頭が足りないので、ルール画面をゆっくり流す。
    """
    white, count = max(whites), len(tiles)
    w, h = cell(count)
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    graph: list[str] = []
    for i, (tile, own) in enumerate(zip(tiles, whites, strict=True)):
        command += ["-threads", "1", "-i", str(tile)]
        still = max(0.1, own - _CARD)  # 録画の中の、ゆっくり流す区間
        slow = (white - own + still) / still
        graph.append(
            f"[{i}:v]setpts='if(lt(T,{still:.4f}),T*{slow:.5f},"
            f"T+{white - own:.4f})/TB',fps={SHEET_FPS}[t{i}]"
        )
    places = "|".join(
        f"{i % columns(count) * w}_{i // columns(count) * h}"
        for i in range(count)
    )
    graph.append(
        "".join(f"[t{i}]" for i in range(count))
        + f"xstack=inputs={count}:layout={places}:fill=black:shortest=1,"
        + f"pad=1920:1080:0:0,{_COLORS}[out]"
    )
    seconds = white + GO_AFTER + OPEN + 0.2
    command += ["-filter_complex", ";".join(graph), "-map", "[out]"]
    run_tool([*command, "-t", f"{seconds:.3f}", *_encode(output, 16)])
    return white


def _prepare(
    videos: Sequence[Path], folder: Path, gate: Gate
) -> tuple[float, list[float | None]]:
    """(並びの中の白, 試合ごとの白)。前の試合で作ってあれば、それを使う。"""
    info = folder / _INFO
    if info.exists():
        data = json.loads(info.read_text(encoding="utf-8"))
        return float(data["white"]), data["whites"]
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as name:
        work = Path(name)
        tiles = [work / f"{i}.mp4" for i in range(len(videos))]
        size = cell(len(videos))
        with ThreadPoolExecutor(_READERS) as threads:
            whites = list(
                threads.map(
                    lambda pair: _shrink(pair[0], size, pair[1], gate),
                    zip(videos, tiles, strict=True),
                )
            )
        found = [w for w in whites if w is not None]
        if not found:
            raise DecorationError("開始をそろえる目印が見つかりません")
        gate.wait()
        # 目印の無い録画は、ほかの録画と同じくらいとみなす
        usual = statistics.median(found)
        white = _tile_up(
            tiles,
            [usual if w is None else w for w in whites],
            work / _SHEET,
        )
        os.replace(work / _SHEET, folder / _SHEET)
    part = info.with_suffix(".part")
    part.write_text(
        json.dumps({"white": white, "whites": whites}), encoding="utf-8"
    )
    os.replace(part, info)
    return white, whites


def after_opening(plan: LineupPlan, end: float) -> LineupPlan:
    """冒頭の予告が end 秒に終わる試合の計画。予告が終わるころに前へ出す。

    録画の始まりが早く、前へ出る間に白くなる試合では、並びが白く埋もれる。
    白が明けて全試合の登場が見えてから、ブキ名が出るまでに前へ出す。
    """
    zoom = max(plan.zoom, end - 0.2)
    if zoom > plan.white - 1.4:
        zoom = max(zoom, plan.white + 0.5)
    return replace(plan, zoom=zoom)


def plan_lineup(lineup: Lineup, folder: Path, gate: Gate) -> LineupPlan:
    """この試合の開始に合わせた計画。目印が無い試合では作れない。"""
    videos = [m.video for m in lineup.matches]
    sheet_white, whites = _prepare(videos, folder, gate)
    own = whites[lineup.index]
    if own is None:
        raise DecorationError("開始をそろえる目印が見つかりません")
    usual = statistics.median(w for w in whites if w is not None)
    return LineupPlan(
        sheet=folder / _SHEET,
        sheet_white=sheet_white,
        white=own,
        index=lineup.index,
        won=tuple(m.won for m in lineup.matches),
        others=tuple(
            (video, usual if white is None else white)
            for i, (video, white) in enumerate(
                zip(videos, whites, strict=True)
            )
            if i != lineup.index
        ),
        # 前へ出てから、白くなる前にルールを読む時間を残す
        zoom=min(3.0, max(1.5, own - 2.4)),
    )
