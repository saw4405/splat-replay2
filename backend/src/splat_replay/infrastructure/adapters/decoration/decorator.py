"""作業プロセスを使って、試合の録画に演出を付けるアダプター。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event

import psutil

from splat_replay.application.interfaces import LoggerPort
from splat_replay.application.interfaces.decoration_progress import (
    DecorationObserver,
    DecorationSnapshot,
)
from splat_replay.application.interfaces.match_decoration import (
    DrawnThumbnail,
    Lineup,
    MatchDecorationError,
    MatchOutcome,
    MatchPast,
    SpokenHistory,
    ThumbnailRequest,
)
from splat_replay.domain.models import VideoAsset
from splat_replay.domain.models.match_reading import MatchRule
from splat_replay.domain.models.match_story import MatchRecord, Tally
from splat_replay.domain.models.recording_metadata import RecordingMetadata
from splat_replay.domain.models.result import BattleResult
from splat_replay.domain.models.rule import Rule

from .assets import DecorationAssets
from .job import Job, JobFolder, Outcome, ThumbnailJob, record_from
from .media import NO_WINDOW

_RULES: dict[Rule, MatchRule] = {
    Rule.SPLAT_ZONES: "area",
    Rule.TOWER_CONTROL: "yagura",
    Rule.RAINMAKER: "hoko",
    Rule.CLAM_BLITZ: "asari",
    Rule.TURF_WAR: "nawabari",
}
_POLL_SECONDS = 0.2
_HISTORY_LIMIT = 300  # 残す試合数
_WORKER_MODULE = "splat_replay.infrastructure.adapters.decoration.worker"
WORKER_FLAG = "--decoration-worker"


def worker_entry() -> list[str]:
    """作業プロセスの起動引数。配布版は本体と同じ実行ファイルを使う。"""
    if getattr(sys, "frozen", False):
        return [WORKER_FLAG]
    return ["-m", _WORKER_MODULE]


class SubprocessMatchDecorator:
    """MatchDecorator の実装。録画中は作業プロセスを待たせる。"""

    def __init__(
        self,
        *,
        assets_root: Path,
        weapons_dir: Path,
        workspace_root: Path,
        history_file: Path,
        records_file: Path,
        designs_file: Path,
        icons_dir: Path,
        is_recording: Callable[[], bool],
        logger: LoggerPort,
        observer: DecorationObserver | None = None,
    ) -> None:
        self._observer = observer
        self._assets = DecorationAssets(assets_root)
        self._weapons_dir = weapons_dir
        self._workspace_root = workspace_root
        self._history_file = history_file
        self._records_file = records_file
        self._designs_file = designs_file
        self._icons_dir = icons_dir
        self._is_recording = is_recording
        self._logger = logger

    def is_available(self) -> bool:
        return self._assets.is_ready()

    @property
    def _workspace(self) -> Path:
        return self._workspace_root / f"run-{os.getpid()}"

    def prepare_workspace(self) -> Path:
        self.clear_workspace()
        self._workspace.mkdir(parents=True, exist_ok=True)
        return self._workspace

    def clear_workspace(self) -> None:
        # 前回の実行が途中で落ちて残したものも片付ける
        for folder in self._workspace_root.glob("run-*"):
            pid = folder.name.removeprefix("run-")
            alive = pid.isdigit() and psutil.pid_exists(int(pid))
            if folder == self._workspace or not alive:
                shutil.rmtree(folder, ignore_errors=True)

    def free_space(self) -> int:
        return shutil.disk_usage(self._workspace).free

    def size_of(self, video: Path) -> int:
        try:
            return video.stat().st_size
        except OSError:
            return 0

    def match_key(self, asset: VideoAsset) -> str:
        found = re.match(r"\d{8}_\d{6}", asset.video.name)
        return found[0] if found else asset.video.stem

    async def decorate(
        self,
        asset: VideoAsset,
        output: Path,
        past: MatchPast,
        cancel_event: Event,
        *,
        opening: bool = False,
        shots: int = 0,
        lineup: Lineup | None = None,
    ) -> MatchOutcome:
        metadata = asset.metadata
        result = metadata.result if metadata else None
        rule = (
            _RULES.get(result.rule)
            if isinstance(result, BattleResult) and result.rule
            else None
        )
        if rule is None:
            raise MatchDecorationError("対応していないルールです")
        job = self._job(asset, output, rule, metadata, past, opening)
        if shots:
            job = replace(job, materials=self._materials(job.key), shots=shots)
        if lineup:
            job = replace(
                job,
                lineup=replace(
                    lineup,
                    matches=tuple(
                        replace(m, video=m.video.resolve())
                        for m in lineup.matches
                    ),
                ),
                lineup_folder=(self._workspace / "lineup").resolve(),
            )
        if self._observer:
            job = replace(job, previews=self._previews(job.key))
        return (await self._run(job, cancel_event)).result

    def _materials(self, key: str) -> Path:
        return (self._workspace / "materials" / key).resolve()

    def _previews(self, name: str) -> Path:
        return (self._workspace / "previews" / name).resolve()

    async def reencode(
        self,
        asset: VideoAsset,
        output: Path,
        cancel_event: Event,
    ) -> None:
        job = self._job(asset, output, None, None, MatchPast())
        await self._run(job, cancel_event)

    def _job(
        self,
        asset: VideoAsset,
        output: Path,
        rule: MatchRule | None,
        metadata: RecordingMetadata | None,
        past: MatchPast,
        opening: bool = False,
    ) -> Job:
        result = metadata.result if metadata else None
        started = metadata.started_at if metadata else None
        return Job(
            source=asset.video.resolve(),
            output=output.resolve(),
            assets_root=self._assets.root.resolve(),
            weapons_dir=self._weapons_dir.resolve(),
            parent_pid=os.getpid(),
            key=self.match_key(asset),
            rule=rule,
            allies=tuple((metadata.allies if metadata else None) or ()),
            enemies=tuple((metadata.enemies if metadata else None) or ()),
            tally=(
                Tally(result.kill, result.death, result.special)
                if isinstance(result, BattleResult)
                else Tally(0, 0, 0)
            ),
            day=(started.month, started.day) if started else (1, 1),
            past=past,
            opening=opening,
        )

    async def _run(
        self,
        job: Job | ThumbnailJob,
        cancel_event: Event,
    ) -> Outcome:
        started = time.monotonic()
        with tempfile.TemporaryDirectory(
            dir=job.output.parent, ignore_cleanup_errors=True
        ) as name:
            folder = JobFolder(Path(name))
            if isinstance(job, ThumbnailJob):
                folder.write_thumbnail_job(job)
            else:
                folder.write_job(job)
            process = await asyncio.to_thread(self._start, folder)
            try:
                await self._follow(process, folder, cancel_event, job.previews)
            finally:
                # 中止・例外のどちらでも、描画プロセスまで確実に終える
                await asyncio.shield(
                    asyncio.to_thread(self._terminate, process)
                )
            outcome = folder.read_outcome()
            if outcome is None or outcome.error is not None:
                job.output.unlink(missing_ok=True)
                self._logger.warning(
                    "演出の作業プロセスが失敗しました",
                    output=str(job.output),
                    exit_code=process.returncode,
                    log=_tail(folder.log),
                )
                raise MatchDecorationError(
                    outcome.error
                    if outcome and outcome.error
                    else "作業プロセスが途中で終わりました"
                )
        self._logger.info(
            "サムネイルを作りました"
            if isinstance(job, ThumbnailJob)
            else "演出入りの動画を作りました",
            source=None if isinstance(job, ThumbnailJob) else str(job.source),
            seconds=round(time.monotonic() - started, 1),
        )
        return outcome

    async def draw_thumbnail(
        self, request: ThumbnailRequest, cancel_event: Event
    ) -> DrawnThumbnail:
        output = (self._workspace / "thumbnail.png").resolve()
        rule = request.rule
        icon = (
            f"rule-labels/{rule.name.lower()}"
            if rule is Rule.TURF_WAR
            else rule.value
        )
        job = ThumbnailJob(
            output=output,
            assets_root=self._assets.root.resolve(),
            parent_pid=os.getpid(),
            session=request.session,
            match_name=request.match_name,
            rule_name=rule.value,
            match_icon=self._icon(request.match_name),
            rule_icon=self._icon(icon),
            materials=tuple(self._materials(key) for key in request.keys),
            used=request.used,
            fixed=request.fixed,
            previews=self._previews("thumbnail") if self._observer else None,
        )
        outcome = await self._run(job, cancel_event)
        try:
            image = await asyncio.to_thread(output.read_bytes)
        except OSError as exc:
            raise MatchDecorationError(
                f"サムネイルを読めません: {exc}"
            ) from exc
        return DrawnThumbnail(image, outcome.design or "")

    def _icon(self, name: str) -> Path | None:
        path = (self._icons_dir / f"{name}.png").resolve()
        return path if path.exists() else None

    def load_designs(self) -> dict[str, str]:
        try:
            rows = json.loads(self._designs_file.read_text(encoding="utf-8"))
            return {str(name): str(design) for name, design in rows}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError) as exc:
            # 同じ案の続きを避けるためだけの記録なので、読めなければ作り直す
            self._logger.warning(
                "サムネイルの記録を読めません", error=str(exc)
            )
            return {}

    def save_designs(self, designs: dict[str, str]) -> None:
        rows = [list(row) for row in designs.items()]
        self._save(self._designs_file, rows[-_HISTORY_LIMIT:])

    def _start(self, folder: JobFolder) -> subprocess.Popen[bytes]:
        folder.set_paused(self._is_recording())
        with folder.log.open("wb") as log:
            try:
                return subprocess.Popen(
                    [sys.executable, *worker_entry(), str(folder.root)],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=NO_WINDOW,
                )
            except OSError as exc:
                raise MatchDecorationError(
                    f"作業プロセスを起動できません: {exc}"
                ) from exc

    async def _follow(
        self,
        process: subprocess.Popen[bytes],
        folder: JobFolder,
        cancel_event: Event,
        images: Path | None,
    ) -> None:
        paused = folder.paused
        seen: DecorationSnapshot | None = None

        def relay() -> None:
            nonlocal seen
            if images is None:
                return
            snapshot = folder.read_status()
            if snapshot is None or snapshot == seen:
                return
            seen = snapshot
            self._tell(lambda o: o.update(snapshot, images))

        self._tell(lambda o: o.set_paused(paused))
        while process.poll() is None:
            if cancel_event.is_set():
                raise asyncio.CancelledError
            recording = self._is_recording()
            if recording != paused:
                folder.set_paused(recording)
                paused = recording
                self._tell(lambda o: o.set_paused(recording))
                self._logger.info(
                    "録画中のため演出の描画を待たせます"
                    if recording
                    else "演出の描画を再開します"
                )
            relay()
            await asyncio.sleep(_POLL_SECONDS)
        # 終わる直前に書かれた分を拾う
        relay()

    def _tell(self, send: Callable[[DecorationObserver], None]) -> None:
        """画面への通知。失敗しても、編集は続ける。"""
        if self._observer is None:
            return
        try:
            send(self._observer)
        except Exception as exc:
            self._logger.warning("演出の状況を伝えられません", error=str(exc))

    @staticmethod
    def _terminate(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is None:
            try:
                family = psutil.Process(process.pid).children(recursive=True)
            except psutil.Error:
                family = []
            process.kill()
            for child in family:
                try:
                    child.kill()
                except psutil.Error:
                    continue
            psutil.wait_procs(family, timeout=10)
        process.wait()

    def load_history(self) -> SpokenHistory:
        try:
            rows = json.loads(self._history_file.read_text(encoding="utf-8"))
            return {str(key): tuple(lines) for key, lines in rows}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError) as exc:
            # 句の重なりを避けるためだけの記録なので、読めなければ作り直す
            self._logger.warning("使った句の記録を読めません", error=str(exc))
            return {}

    def save_history(self, history: SpokenHistory) -> None:
        rows = [[key, list(lines)] for key, lines in history.items()]
        self._save(self._history_file, rows[-_HISTORY_LIMIT:])

    def load_records(self) -> list[MatchRecord]:
        try:
            rows = json.loads(self._records_file.read_text(encoding="utf-8"))
            return [record_from(row) for row in rows]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # 過去と比べるためだけの記録なので、読めなければ作り直す
            self._logger.warning("試合の記録を読めません", error=str(exc))
            return []

    def save_records(self, records: Sequence[MatchRecord]) -> None:
        rows = [asdict(r) for r in records]
        self._save(self._records_file, rows[-_HISTORY_LIMIT:])

    def _save(self, path: Path, rows: Sequence[object]) -> None:
        part = path.with_suffix(".part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            part.write_text(
                json.dumps(rows, ensure_ascii=False), encoding="utf-8"
            )
            os.replace(part, path)
        except OSError as exc:
            self._logger.warning(
                "演出の記録を保存できません", path=str(path), error=str(exc)
            )


def _tail(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-1500:]
    except OSError:
        return ""
