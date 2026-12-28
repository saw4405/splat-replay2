"""1試合の読み取り・描画・書き出しを行う作業プロセス。

本体のバックエンドは子プロセスを作れない設定で動くので、別のプログラムとして
起動する。落ちても本体と元録画には影響しない。
"""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing.synchronize import Event as ProcessEvent
from pathlib import Path

import cv2
import numpy as np
import psutil

from splat_replay.application.interfaces.match_decoration import MatchOutcome
from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.models.match_story import (
    MatchRecord,
    MatchStory,
    Standing,
)
from splat_replay.domain.services.match_commentary import (
    SpokenLine,
    plan_commentary,
)
from splat_replay.domain.services.match_opening import (
    SPEAK_AT,
    choose_line,
    opening_seconds,
    pick_scene,
)

from splat_replay.domain.services.match_result import longest_life
from splat_replay.domain.services.session_thumbnail import (
    choose_design,
    rate_designs,
)

from .assets import DecorationAssets
from .errors import DecorationError
from .gate import Gate
from .lineup import after_opening, plan_lineup
from .job import Job, JobFolder, Outcome, ThumbnailJob
from .materials import load_materials, save_materials
from .media import probe, read_audio
from .painting.lineup import LineupPlan
from .painting.opening import OpeningPlan
from .painting.overlay import Caption, Extras
from .painting.standing import StandingPlan
from .photos import Photo, plan_photos
from .reading.drinks import DrinkReading, read_drinks
from .reading.lamps import LampTrack, read_lamp_track
from .preview import StatusWriter, plan_preview
from .painting.thumbnail import (
    CannotDraw,
    ThumbnailContent,
    ThumbnailPainter,
    save_png,
)
from .props import ResultPlanner, ScenePlans, SpawnPlan
from .reading.reader import MatchProfile, SideScan, read_match
from .reading.rule_card import read_card_end
from .reading.special_gauge import SpecialReading, read_specials
from .render import FPS, Overlay, Preview, render_video
from .sound import mix_sound, mouth_shapes

_POLL_SECONDS = 0.2
_MAX_PROCESSES = 8
PoolStarter = Callable[[], ProcessPoolExecutor]


# 描画プロセスごとに、起動時の引数で1回だけ入れる。引数としては渡せない
_open: ProcessEvent | None = None


def _start_process(event: ProcessEvent) -> None:
    global _open
    _open = event
    cv2.setNumThreads(1)  # 並べて動かすので、スレッドの取り合いを防ぐ


class PoolGate:
    """描画プロセスの中で、録画中は待つ。"""

    def wait(self) -> None:
        if _open is not None:
            _open.wait()


def _stop_everything() -> None:
    me = psutil.Process()
    for child in me.children(recursive=True):
        try:
            child.kill()
        except psutil.Error:
            continue
    os._exit(1)


def _watch(
    folder: JobFolder, parent: psutil.Process, go: ProcessEvent
) -> None:
    """録画中かどうかを伝える。本体がいなくなったら、すべて終える。"""
    while True:
        if not parent.is_running() or not folder.root.exists():
            _stop_everything()
        if folder.paused:
            go.clear()
        else:
            go.set()
        time.sleep(_POLL_SECONDS)


def _optional[T](name: str, read: Callable[[], T]) -> T | None:
    """確かに読めなければ、その演出だけを出さない。"""
    try:
        return read()
    except Exception:  # 1つの演出の失敗で、ほかの演出まで捨てない
        print(f"{name}の演出を付けません")
        traceback.print_exc()
        return None


def _plan_opening(
    job: Job,
    match: MatchReading,
    spoken: Sequence[SpokenLine],
    assets: DecorationAssets,
    gate: Gate,
) -> OpeningPlan | None:
    seconds = opening_seconds(read_card_end(job.source, gate))
    scene = pick_scene(match, seconds)
    if scene is None:
        return None
    used = {p.line.name for p in spoken}
    line = choose_line(scene, assets.voice_lines, used, job.past.lines)
    if line is None:
        return None
    mouth = SPEAK_AT, mouth_shapes(assets.voice(line.name))
    return OpeningPlan(scene, line.name, mouth)


def _plan_scenes(
    job: Job,
    match: MatchReading,
    story: MatchStory,
    assets: DecorationAssets,
    folder: Path,
    gate: Gate,
    photographed: bool,
) -> ScenePlans:
    """登場の問いは、リザルトで答えを出せるときだけ出すので、一緒に決める。"""
    folder.mkdir(exist_ok=True)
    planner = ResultPlanner(job.source, match, story, assets, folder, gate)
    result = _optional(
        "リザルト",
        lambda: planner.plan(
            job.past.recent, job.past.records, photographed=photographed
        ),
    )
    spawn = None
    if story.spawn_at is not None:
        spawn = SpawnPlan(story.spawn_at, result.rival if result else None)
    return ScenePlans(job.source, story, spawn, result)


def _plan_standing(
    past: Standing | None, match: MatchReading, scenes: ScenePlans | None
) -> StandingPlan | None:
    """登場シーンが終わってから、射出されるまで。"""
    if past is None or scenes is None or scenes.spawn is None:
        return None
    start, end = scenes.spawn.at + 0.12, match.zero + 0.95
    return StandingPlan(past, start, end) if end - start >= 1.5 else None


def _read_extras(
    job: Job,
    match: MatchReading,
    read_story: Callable[[], MatchStory],
    side: SideScan,
    props: Path,
    spoken: Sequence[SpokenLine],
    assets: DecorationAssets,
    pool: ProcessPoolExecutor,
    gate: Gate,
) -> tuple[Extras, MatchStory | None]:
    ink = np.array([match.us, match.them], np.float32)

    def lamps() -> LampTrack:
        return read_lamp_track(
            job.source,
            side.bands,
            side.lamps,
            ink,
            match.raw_squad,
            match.maps,
            match.overtime_spans,
            match.duration,
            assets,
            pool,
            PoolGate(),
        )

    def drinks() -> DrinkReading:
        return read_drinks(
            job.source, match, side.cans, assets.root, pool, PoolGate()
        )

    def opening() -> OpeningPlan | None:
        if not job.opening:
            return None
        return _plan_opening(job, match, spoken, assets, gate)

    def special() -> SpecialReading | None:
        return read_specials(job.source, match.specials, gate)

    def scenes() -> ScenePlans | None:
        story = story_job.result()
        if story is None:
            return None
        # 勝敗画面が無い試合では、写真を見せる所も無い
        shown = bool(photo_job.result()) and match.finish is not None
        return _plan_scenes(job, match, story, assets, props, gate, shown)

    def photos() -> tuple[Photo, ...]:
        return plan_photos(job.source, match, props, gate)

    def lineup() -> LineupPlan | None:
        if job.lineup is None or job.lineup_folder is None:
            return None
        return plan_lineup(job.lineup, job.lineup_folder, gate)

    with ThreadPoolExecutor(7) as threads:
        photo_job = threads.submit(lambda: _optional("写真", photos))
        story_job = threads.submit(
            lambda: _optional("登場とリザルト", read_story)
        )
        lamp_job = threads.submit(lambda: _optional("イカランプ", lamps))
        drink_job = threads.submit(lambda: _optional("ドリンク", drinks))
        special_job = threads.submit(lambda: _optional("スペシャル", special))
        scene_job = threads.submit(lambda: _optional("登場とリザルト", scenes))
        lineup_job = threads.submit(lambda: _optional("全試合の並び", lineup))
        plan = _optional("冒頭の予告", opening)
        beside = lineup_job.result()
        if beside and plan:
            beside = after_opening(beside, plan.end)
        story = story_job.result()
        found = scene_job.result()
        extras = Extras(
            opening=(job.source, plan) if plan else None,
            lamps=lamp_job.result(),
            drinks=drink_job.result(),
            special=special_job.result(),
            special_name=story.special_name if story else None,
            scenes=found,
            lineup=beside,
            dreams=job.source,
            standing=_plan_standing(job.past.standing, match, found),
            photos=photo_job.result() or (),
        )
        return extras, story


def _process(
    job: Job,
    props: Path,
    pool: ProcessPoolExecutor,
    gate: Gate,
    status: StatusWriter,
) -> MatchOutcome:
    if job.rule is None:
        seconds = probe(job.source)[0]
        render_video(
            job.source,
            None,
            lambda: read_audio(job.source, 0.0, seconds),
            seconds,
            job.output,
            pool,
            PoolGate(),
        )
        return MatchOutcome()
    status.reading(0, 0)
    assets = DecorationAssets(job.assets_root)
    match, read_story, side = read_match(
        job.source,
        job.rule,
        assets,
        MatchProfile(
            job.weapons_dir, job.allies, job.enemies, job.tally, job.day
        ),
        pool,
        PoolGate(),
        gate,
        status.reading,
    )
    spoken = [
        p
        for p in plan_commentary(
            match, assets.voice_lines, job.key, job.past.lines
        )
        if p.t >= 0 and p.end <= match.duration
    ]
    extras, story = _read_extras(
        job, match, read_story, side, props, spoken, assets, pool, gate
    )
    overlay = Overlay(
        job.assets_root,
        match,
        tuple(
            Caption(p.t, p.line.seconds, p.line.text, p.cue) for p in spoken
        ),
        tuple((p.t, mouth_shapes(assets.voice(p.line.name))) for p in spoken),
        job.key,
        extras,
    )
    preview = None
    if status.images is not None:
        planned = _optional(
            "進捗表示", lambda: plan_preview(match, extras, FPS)
        )
        if planned:
            frames, cards = planned
            status.plan(frames, cards)

            def on_chunk(done: int, total: int) -> None:
                status.drawn(done, total)
                if done == total:
                    status.finishing()

            preview = Preview(
                status.images, tuple(f.number for f in frames), on_chunk
            )

    def materials() -> None:
        if job.materials and job.shots:
            save_materials(
                job.source,
                match,
                props / "me.png",
                job.materials,
                job.shots,
                gate,
            )

    with ThreadPoolExecutor(2) as threads:
        # 音とサムネイルの素材は、映像を描いている間に作る
        threads.submit(lambda: _optional("サムネイル", materials))
        sound = threads.submit(
            mix_sound,
            job.source,
            match,
            spoken,
            assets,
            match.duration,
            opening=extras.opening[1] if extras.opening else None,
            drinks=extras.drinks,
            special=extras.special,
            lineup=extras.lineup,
            standing=extras.standing,
            photos=extras.photos,
        )
        render_video(
            job.source,
            overlay,
            sound.result,
            match.duration,
            job.output,
            pool,
            PoolGate(),
            preview,
        )
    return MatchOutcome(
        tuple(p.line.name for p in spoken),
        _record(job, match, story, extras) if story else None,
    )


def _record(
    job: Job, match: MatchReading, story: MatchStory, extras: Extras
) -> MatchRecord:
    result = extras.scenes.result if extras.scenes else None
    a, b = longest_life(match, story)
    return MatchRecord(
        job.key,
        result.pattern if result else None,
        story.points,
        round(b - a, 1),
    )


def _draw_thumbnail(job: ThumbnailJob, status: StatusWriter) -> str:
    """選んだ案を描いて、その名前を返す。素材が足りない案は飛ばす。"""
    materials = tuple(load_materials(p) for p in job.materials)
    rated = rate_designs(
        job.session,
        sum(bool(m and m.scenes) for m in materials),
        sum(bool(m and m.hero) for m in materials),
    )
    content = ThumbnailContent(
        job.session,
        job.match_name,
        job.rule_name,
        job.match_icon,
        job.rule_icon,
        materials,
    )
    assets = DecorationAssets(job.assets_root)
    skip: set[str] = set()
    while True:
        fixed = next((d for d in rated if d == job.fixed), None)
        if fixed is None or fixed in skip:
            fixed = choose_design(rated, job.used, skip)
        if fixed is None:
            raise DecorationError("作れるサムネイルの案がありません")
        try:
            painter = ThumbnailPainter(assets, content)
            image = painter.draw(fixed)
        except CannotDraw as exc:
            print(f"サムネイルの案 {fixed} を使えません: {exc}")
            skip.add(fixed)
            continue
        save_png(image, job.output)
        _optional("サムネイルの途中", lambda: status.thumbnail(painter.stages))
        return fixed


def _work(folder: JobFolder, go: ProcessEvent, start: PoolStarter) -> Outcome:
    if drawing := folder.read_thumbnail_job():
        status = StatusWriter(folder, drawing.previews)
        return Outcome(design=_draw_thumbnail(drawing, status))
    pool = start()
    try:
        job = folder.read_job()
        status = StatusWriter(folder, job.previews)
        return Outcome(_process(job, folder.props, pool, go, status))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def run(root: Path) -> int:
    folder = JobFolder(root)
    job = folder.read_thumbnail_job() or folder.read_job()
    # 次の試合の検出を妨げないよう、優先度を下げる（子プロセスにも効く）
    psutil.Process().nice(
        psutil.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 10
    )
    context = multiprocessing.get_context("spawn")
    go = context.Event()
    go.set()
    threading.Thread(
        target=_watch,
        args=(folder, psutil.Process(job.parent_pid), go),
        daemon=True,
    ).start()
    count = max(1, min(_MAX_PROCESSES, (os.cpu_count() or 4) - 2))

    def start() -> ProcessPoolExecutor:
        return ProcessPoolExecutor(count, context, _start_process, (go,))

    try:
        folder.write_outcome(_work(folder, go, start))
        return 0
    except Exception as exc:  # 理由を本体へ渡し、演出なしの編集へ切り替える
        traceback.print_exc()
        known = isinstance(exc, DecorationError)
        reason = str(exc) if known else f"{type(exc).__name__}: {exc}"
        folder.write_outcome(Outcome(error=reason))
        return 1


def main(arguments: list[str]) -> int:
    return run(Path(arguments[0]))


if __name__ == "__main__":
    # -m で起動すると、このファイルは別名（__main__）でも読まれる。描画プロセス
    # と同じ名前のものを使う
    from splat_replay.infrastructure.adapters.decoration import worker

    raise SystemExit(worker.main(sys.argv[1:]))
