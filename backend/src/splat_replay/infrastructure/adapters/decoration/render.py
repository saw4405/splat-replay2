"""演出を1コマずつ重ね、録画と同じ長さの動画に書き出す。"""

from __future__ import annotations

import contextlib
import pickle
import subprocess
import tempfile
import wave
from collections.abc import Callable, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


from splat_replay.domain.models.match_reading import MatchReading

from .assets import SAMPLE_RATE, DecorationAssets
from .errors import DecorationError
from .gate import Gate
from .media import (
    HARDWARE,
    HEIGHT,
    NO_WINDOW,
    WIDTH,
    read_frames,
    run_tool,
)
from .painting.character import Mouth
from .painting.overlay import Caption, Extras, MatchOverlay
from .preview import save_shot
from .sound import Wave

FPS = 60
_CHUNK = 240  # 1つの作業で描くコマ数


@dataclass(frozen=True)
class Overlay:
    """描画に渡す1試合分のデータ。別プロセスへ渡せる値だけを持つ。"""

    assets_root: Path
    match: MatchReading
    captions: tuple[Caption, ...]
    mouths: tuple[Mouth, ...]
    key: str
    extras: Extras = Extras()

    def open(self) -> MatchOverlay:
        return MatchOverlay(
            DecorationAssets(self.assets_root),
            self.match,
            self.captions,
            self.mouths,
            self.key,
            self.extras,
        )


@dataclass(frozen=True)
class Preview:
    """描いている途中で見せるコマ。on_chunk には、描き終えた数と総数が渡る。"""

    folder: Path
    frames: tuple[int, ...]
    on_chunk: Callable[[int, int], None]


@lru_cache(1)
def _painter(plan: Path) -> MatchOverlay:
    """描画プロセスの中で、作った絵を次の作業でも使い回す。"""
    overlay = pickle.loads(plan.read_bytes())
    assert isinstance(overlay, Overlay)
    return overlay.open()


def _encoder(output: Path) -> list[str]:
    """録画と同じ色（BT.709）で書き出す。"""
    return [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
        "setparams=range=tv:colorspace=bt709:color_primaries=bt709"
        ":color_trc=bt709",
        "-c:v",
        "libx264",
        "-preset",
        "faster",
        "-crf",
        "22",
        "-threads",
        "2",
        str(output),
    ]


def render_chunk(
    path: Path,
    plan: Path | None,
    first: int,
    count: int,
    output: Path,
    gate: Gate,
    folder: Path | None = None,
    shots: tuple[int, ...] = (),
) -> None:
    """first コマ目から count コマを書き出す。plan は Overlay を保存したファイル。

    無ければ録画のまま書き出す。shots のコマは、元の絵と演出入りの絵を
    folder にも置く。
    """
    painter = _painter(plan) if plan else None
    encoder = subprocess.Popen(
        _encoder(output),
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    assert encoder.stdin is not None
    start = first / FPS
    written, last = 0, None
    try:
        for f in read_frames(
            path,
            fps=FPS,
            start=start - 0.004,
            count=count,
            hwaccel=HARDWARE,
            threads=1,
            gate=gate,
        ):
            shot = folder is not None and first + written in shots
            if folder is not None and shot:
                save_shot(folder, "raw", first + written, f)
            if painter:
                painter.paint(f, start + written / FPS)
            if folder is not None and shot:
                save_shot(folder, "decorated", first + written, f)
            last = f
            encoder.stdin.write(last.data)
            written += 1
        if last is None:
            raise DecorationError(f"{start:.1f}秒より後の映像を読めません")
        for _ in range(count - written):  # 録画末尾の端数
            encoder.stdin.write(last.data)
        encoder.stdin.close()
        if encoder.wait():
            raise DecorationError("映像を書き出せませんでした")
    except BrokenPipeError as exc:
        raise DecorationError("映像を書き出せませんでした") from exc
    finally:
        if painter:
            painter.close()
        if encoder.poll() is None:
            encoder.kill()
            encoder.wait()


def _write_wav(path: Path, sound: Wave) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        data = (sound.clip(-1, 1) * 32767).astype("<i2")
        w.writeframes(data.tobytes())


def _encode_sound(sound: Callable[[], Wave], work: Path) -> Path:
    """音を圧縮する。結合のときは写すだけにして、直列の待ちを無くす。"""
    raw, output = work / "sound.wav", work / "sound.mka"
    _write_wav(raw, sound())
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(raw)]
    run_tool([*command, "-c:a", "aac", "-b:a", "192k", str(output)])
    raw.unlink()
    return output


def render_video(
    path: Path,
    overlay: Overlay | None,
    sound: Callable[[], Wave],
    seconds: float,
    output: Path,
    pool: Executor,
    pool_gate: Gate,
    preview: Preview | None = None,
) -> None:
    """映像を区切って並列に描き、音と合わせて1本にする。

    sound は、別に作っている音を待って返す。圧縮は、映像を描く間に済ませる。
    """
    total = round(seconds * FPS)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        plan = work / "overlay.pkl" if overlay else None
        if plan:
            plan.write_bytes(pickle.dumps(overlay))
        starts = range(0, total, _CHUNK)
        parts = [work / f"{first:07d}.mp4" for first in starts]
        jobs = [
            pool.submit(
                render_chunk,
                path,
                plan,
                first,
                min(_CHUNK, total - first),
                part,
                pool_gate,
                preview.folder if preview else None,
                tuple(
                    n
                    for n in (preview.frames if preview else ())
                    if first <= n < first + _CHUNK
                ),
            )
            for first, part in zip(starts, parts, strict=True)
        ]
        with ThreadPoolExecutor(1) as thread:
            encoded = thread.submit(_encode_sound, sound, work)
            for done, job in enumerate(as_completed(jobs), 1):
                job.result()
                if preview:
                    preview.on_chunk(done, len(jobs))
            _join(parts, total, encoded.result(), work, output)


def _join(
    parts: Sequence[Path], total: int, sound: Path, work: Path, output: Path
) -> None:
    """つなぎ終えた部品から消す。2本分の容量を使わないため。"""
    index = work / "parts.txt"
    index.write_text(
        "".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8"
    )
    errors = work / "join.log"
    command = ["ffmpeg", "-v", "error", "-nostdin", "-y"]
    command += ["-progress", "pipe:1", "-stats_period", "0.1"]
    command += ["-f", "concat", "-safe", "0", "-i", str(index)]
    command += ["-i", str(sound), "-map", "0:v", "-map", "1:a"]
    command += ["-c", "copy", str(output)]
    waiting, frames = list(parts), 0
    with errors.open("wb") as log:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=log,
            creationflags=NO_WINDOW,
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                key, _, value = line.decode("ascii", "replace").partition("=")
                if key != "frame" or not value.strip().isdigit():
                    continue
                frames = int(value)
                # 次の部品を書き出していれば、前の部品は読み終えている
                done = frames // _CHUNK - 1
                while len(parts) - len(waiting) < done:
                    with contextlib.suppress(OSError):
                        waiting.pop(0).unlink(missing_ok=True)
        except BaseException:
            process.kill()
            raise
        finally:
            process.stdout.close()
            code = process.wait()
    if not code and frames != total:
        raise DecorationError(f"映像が欠けました: {frames}/{total}コマ")
    if code:
        detail = errors.read_text("utf-8", "replace").strip()[-600:]
        raise DecorationError(f"映像をつなげませんでした: {detail}")
