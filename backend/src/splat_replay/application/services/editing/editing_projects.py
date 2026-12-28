"""録画を編集プロジェクトとして保存し、明示操作で出力する。"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import asdict, replace
from datetime import date, time, timedelta
from pathlib import Path
from threading import Event
from typing import Any, BinaryIO, Literal

from splat_replay.application.services.editing.subtitle_processor import (
    SubtitleProcessor,
)
from splat_replay.application.services.editing.title_description_generator import (
    TitleDescriptionGenerator,
)
from splat_replay.application.services.playback.video_preview import (
    VideoPreviewService,
)


from splat_replay.application.interfaces import (
    ConfigPort,
    VideoAssetRepositoryPort,
    VideoEditorPort,
)
from splat_replay.application.interfaces.data import Caption
from splat_replay.application.interfaces.editing_projects import (
    EditingProjectRepository,
    WaveformExtractor,
)
from splat_replay.application.interfaces.editing_timeline import (
    TimelineRenderer,
)
from splat_replay.application.interfaces.upload import UploadPort
from splat_replay.application.services.common.settings_service import (
    SettingsService,
)
from splat_replay.application.services.editing.timeline_codec import (
    decode_timeline,
)
from splat_replay.application.services.editing.prepare_timeline import (
    PrepareTimeline,
    recording_asset_id,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.domain.models.editing_timeline import Timeline, TimelineTrack
from splat_replay.domain.models import TIME_RANGES
from splat_replay.domain.models.result import BattleResult, SalmonResult
from splat_replay.domain.models.video_asset import VideoAsset
from splat_replay.domain.services.timeline_composer import TimelineSource


class UploadUncertain(RuntimeError):
    """投稿の成否を外部サービスで確認する必要がある。"""


class ProjectConflict(ValueError):
    """他の操作によって保存済みプロジェクトが変更された。"""


class EditingProjectsService:
    def __init__(
        self,
        config: ConfigPort,
        repository: EditingProjectRepository,
        prepare_timeline: PrepareTimeline,
        renderer: TimelineRenderer,
        video_editor: VideoEditorPort,
        upload_port: UploadPort,
        settings_service: SettingsService,
        recording_repository: VideoAssetRepositoryPort,
        subtitle_processor: SubtitleProcessor | None = None,
        title_generator: TitleDescriptionGenerator | None = None,
        video_preview_service: VideoPreviewService | None = None,
        waveform_extractor: WaveformExtractor | None = None,
    ) -> None:
        self.config = config
        self.repository = repository
        self.prepare = prepare_timeline
        self.renderer = renderer
        self.video_editor = video_editor
        self.upload_port = upload_port
        self.settings_service = settings_service
        self.recordings = recording_repository
        self.subtitle_processor = subtitle_processor
        self.title_generator = title_generator
        self.video_preview_service = video_preview_service
        self.waveform_extractor = waveform_extractor
        self._lock = asyncio.Lock()

    def workspace_busy(self) -> bool:
        return self._lock.locked() or bool(
            self._workspace().get("pending_delete")
        )

    def _assets(self) -> dict[str, dict[str, Any]]:
        return {item["id"]: item for item in self.repository.list_assets()}

    def _presets(self) -> dict[str, TimelineSource]:
        return {
            key: TimelineSource(
                key, value["name"], value["kind"], value["duration_seconds"]
            )
            for key, value in self._assets().items()
        }

    def _safe_recording_path(self, path: Path) -> Path:
        root = self.recordings.get_recorded_dir().resolve()
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("録画ファイルの保存先が不正です")
        return path

    def _group(
        self, project: dict[str, Any], *, selected: bool = False
    ) -> list[VideoAsset]:
        assets = {
            recording_asset_id(item): item
            for item in self.recordings.list_recordings()
        }
        items = [
            battle
            for battle in project["battles"]
            if not selected or battle["selected"]
        ]
        missing = [item["id"] for item in items if item["id"] not in assets]
        if missing:
            raise FileNotFoundError(
                "元録画が見つかりません: " + ", ".join(missing)
            )
        result = [assets[item["id"]] for item in items]
        for item in result:
            self._safe_recording_path(item.video)
            if item.subtitle is not None:
                self._safe_recording_path(item.subtitle)
        return result

    def _workspace(self) -> dict[str, Any]:
        autosave = self.config.get_video_edit_settings().composition.autosave
        try:
            project = self.repository.get_project("workspace")
        except FileNotFoundError:
            timeline = Timeline(
                tracks=(
                    TimelineTrack("battle-video", "映像", "video"),
                    TimelineTrack("preset-audio-0", "音源 1", "audio"),
                )
            )
            return {
                "id": "workspace",
                "version": 1,
                "revision": 1,
                "title": "手動編集",
                "completed": False,
                "autosave": autosave,
                "keep_recordings": True,
                "preserve_recordings": True,
                "timeline": asdict(timeline),
                "timeline_edited": False,
                "battles": [],
                "output": None,
                "day": None,
                "slot": None,
                "manual_ids": [],
            }
        project["autosave"] = autosave
        return project

    async def get_workspace(self) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace()
            if pending := project.get("pending_delete"):
                await self._finish_deletion(
                    project, pending["id"], pending["filename"]
                )
            return self._public(project)

    def _workspace_revision(self, revision: int) -> dict[str, Any]:
        if not self.config.get_behavior_settings().manual_editing:
            raise ProjectConflict("手動編集モードに切り替えてください")
        project = self._workspace()
        if project["revision"] != revision:
            raise ProjectConflict(
                "編集内容が更新されています。再読み込みしてください"
            )
        return project

    def manual_recordings(self) -> set[Path]:
        ids = set(self._workspace()["manual_ids"])
        return {
            self._safe_recording_path(asset.video).resolve()
            for asset in self.recordings.list_recordings()
            if recording_asset_id(asset) in ids
        }

    def claimed_recordings(self) -> set[Path]:
        ids = {battle["id"] for battle in self._workspace()["battles"]}
        return {
            self._safe_recording_path(asset.video).resolve()
            for asset in self.recordings.list_recordings()
            if recording_asset_id(asset) in ids
        }

    @staticmethod
    def _remove_sources(timeline: Timeline, removed: set[str]) -> Timeline:
        removed_clips = {
            clip.id
            for track in timeline.tracks
            for clip in track.clips
            if clip.asset_id in removed
        }
        tracks = []
        for track in timeline.tracks:
            previous_end = 0
            clips = []
            for clip in sorted(track.clips, key=lambda item: item.start_frame):
                if clip.id in removed_clips:
                    continue
                overlap = max(0, previous_end - clip.start_frame)
                if (
                    clip.transition
                    and clip.transition.duration_frames != overlap
                ):
                    transition = (
                        replace(clip.transition, duration_frames=overlap)
                        if overlap
                        else None
                    )
                    clip = replace(clip, transition=transition)
                clips.append(clip)
                previous_end = clip.end_frame
            tracks.append(replace(track, clips=tuple(clips)))
        return replace(
            timeline,
            tracks=tuple(tracks),
            captions=tuple(
                cue
                for cue in timeline.captions
                if cue.clip_id not in removed_clips
            ),
        )

    async def update_workspace(
        self,
        revision: int,
        title: str,
        timeline: dict[str, Any],
        selected_ids: list[str],
        previous_selected_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            if project.get("pending_delete"):
                raise ProjectConflict("元録画の削除を再実行してください")
            selected = set(selected_ids)
            available = {
                recording_asset_id(item): item
                for item in self.recordings.list_recordings()
                if item.metadata is not None and item.video.is_file()
            }
            if (
                len(selected) != len(selected_ids)
                or not selected <= available.keys()
            ):
                raise ValueError("選択した録画が見つかりません")
            value = decode_timeline(timeline)
            previous = set(previous_selected_ids or [])
            if previous_selected_ids is not None:
                value = self._remove_sources(value, previous - selected)
                additions = [
                    available[key]
                    for key in selected_ids
                    if key not in previous
                ]
                for asset in additions:
                    self._safe_recording_path(asset.video)
                    if asset.subtitle:
                        self._safe_recording_path(asset.subtitle)
                if additions:
                    added = await self.prepare.build(
                        additions, EditCompositionSettings(), {}
                    )
                    if added.fps != value.fps:
                        added = self._resample(added, value.fps)
                    offset = value.duration_frames
                    source = next(
                        track
                        for track in added.tracks
                        if track.kind == "video"
                    )
                    ids = {clip.id: uuid.uuid4().hex for clip in source.clips}
                    clips = tuple(
                        replace(
                            clip,
                            id=ids[clip.id],
                            start_frame=offset + clip.start_frame,
                        )
                        for clip in source.clips
                    )
                    tracks = list(value.tracks)
                    index = next(
                        (
                            i
                            for i, track in enumerate(tracks)
                            if track.kind == "video" and not track.locked
                        ),
                        None,
                    )
                    if index is None:
                        tracks.append(
                            replace(source, id=uuid.uuid4().hex, clips=clips)
                        )
                    else:
                        tracks[index] = replace(
                            tracks[index], clips=tracks[index].clips + clips
                        )
                    value = replace(
                        value,
                        tracks=tuple(tracks),
                        captions=value.captions
                        + tuple(
                            replace(
                                cue,
                                id=uuid.uuid4().hex,
                                clip_id=ids.get(cue.clip_id or ""),
                                start_frame=offset + cue.start_frame,
                                end_frame=offset + cue.end_frame,
                            )
                            for cue in added.captions
                        ),
                    )
            if not value.asset_ids <= set(self._assets()) | selected:
                raise ValueError("選択していない素材が指定されています")
            known = {battle["id"]: battle for battle in project["battles"]}
            battles = []
            for number, key in enumerate(selected_ids, 1):
                asset = available[key]
                self._safe_recording_path(asset.video)
                if key not in known:
                    result = asset.metadata.result if asset.metadata else None
                    known[key] = {
                        "id": key,
                        "selected": True,
                        "duration_seconds": await self.video_editor.get_video_length(
                            asset.video
                        )
                        or 0.0,
                        "result_url": f"/api/edit-projects/recordings/{key}/result"
                        if self._recording_result_path(asset)
                        else None,
                        **{
                            name: getattr(result, name, None)
                            for name in ("kill", "death", "special")
                        },
                    }
                battles.append({**known[key], "number": number})
            details = {
                (info["day"], info["slot"], info["match"])
                for key in selected_ids
                for info in [self._recording_details(available[key])]
            }
            day, slot, _ = (
                next(iter(details))
                if len(details) == 1
                else (None, None, None)
            )
            project.update(
                day=day,
                slot=slot,
                title=title,
                battles=battles,
                timeline=asdict(value),
                timeline_edited=True,
            )
            if previous_selected_ids is None:
                project.update(
                    revision=revision + 1,
                    manual_ids=sorted(set(project["manual_ids"]) | selected),
                )
                self.repository.save_project(project)
            return self._public(project)

    async def reset_workspace(self, revision: int) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            if (project.get("output") or {}).get(
                "upload_status"
            ) == "unknown" or project.get("pending_delete"):
                raise ProjectConflict(
                    "途中の操作を解決してからリセットしてください"
                )
            if project["output"]:
                project.setdefault("past_outputs", []).append(
                    project["output"]
                )
            project.update(
                day=None,
                slot=None,
                battles=[],
                title="手動編集",
                timeline=asdict(
                    Timeline(
                        tracks=(
                            TimelineTrack("battle-video", "映像", "video"),
                            TimelineTrack("preset-audio-0", "音源 1", "audio"),
                        )
                    )
                ),
                timeline_edited=False,
                output=None,
                revision=revision + 1,
            )
            self.repository.save_project(project)
            return self._public(project)

    async def delete_workspace_recording(
        self, asset_id: str, revision: int
    ) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            pending = project.get("pending_delete")
            if pending and pending["id"] != asset_id:
                raise ProjectConflict("途中の録画削除を再実行してください")
            if not pending:
                asset = next(
                    (
                        a
                        for a in self.recordings.list_recordings()
                        if recording_asset_id(a) == asset_id
                        and a.metadata is not None
                    ),
                    None,
                )
                if asset is None:
                    raise FileNotFoundError("元録画が見つかりません")
                path = self._safe_recording_path(asset.video)
                pending = {"id": asset_id, "filename": path.name}
                project["pending_delete"] = pending
                self.repository.save_project(project)
            await self._finish_deletion(project, asset_id, pending["filename"])
            return self._public(project)

    async def _finish_deletion(
        self, project: dict[str, Any], asset_id: str, filename: str
    ) -> None:
        path = self._safe_recording_path(
            self.recordings.get_recorded_dir() / filename
        )
        if not await asyncio.to_thread(self.recordings.delete_recording, path):
            raise RuntimeError("元録画の削除を完了できませんでした")
        project["timeline"] = asdict(
            self._remove_sources(
                decode_timeline(project["timeline"]), {asset_id}
            )
        )
        project["battles"] = [
            item for item in project["battles"] if item["id"] != asset_id
        ]
        del project["pending_delete"]
        project["revision"] += 1
        self.repository.save_project(project)

    @staticmethod
    def _recording_details(asset: VideoAsset | None) -> dict[str, Any]:
        day = slot = match = rule = started_at = filename = None
        if asset is not None:
            filename = asset.video.name
            metadata = asset.metadata
            if metadata is not None:
                started = metadata.started_at
                if started is not None:
                    started_at = started.isoformat()
                    for start, end in TIME_RANGES:
                        current = started.time()
                        if (start < end and start <= current < end) or (
                            start > end and (current >= start or current < end)
                        ):
                            day = (
                                started.date() - timedelta(days=1)
                                if start > end and current < end
                                else started.date()
                            ).isoformat()
                            slot = start.isoformat()
                            break
                result = metadata.result
                if isinstance(result, BattleResult):
                    match = result.match.value if result.match else None
                    rule = result.rule.value if result.rule else None
                elif isinstance(result, SalmonResult):
                    match = "salmon"
                    rule = result.stage.value
        return {
            "filename": filename,
            "started_at": started_at,
            "day": day,
            "slot": slot,
            "match": match,
            "rule": rule,
        }

    def _recording_result_path(self, asset: VideoAsset) -> Path | None:
        if asset.thumbnail is None or not asset.thumbnail.is_file():
            return None
        try:
            return self._safe_recording_path(asset.thumbnail)
        except ValueError:
            return None

    def recording_result_path(self, asset_id: str) -> Path:
        for asset in self.recordings.list_recordings():
            if (
                recording_asset_id(asset) == asset_id
                and asset.metadata is not None
                and asset.video.is_file()
            ):
                self._safe_recording_path(asset.video)
                path = self._recording_result_path(asset)
                if path is not None:
                    return path
        raise FileNotFoundError("リザルト画像が見つかりません")

    async def recording_groups(self) -> list[dict[str, Any]]:
        groups: dict[
            tuple[str | None, str | None, str | None], list[dict[str, Any]]
        ] = {}
        for asset in self.recordings.list_recordings():
            if asset.metadata is None or not asset.video.is_file():
                continue
            self._safe_recording_path(asset.video)
            info = self._recording_details(asset)
            result = asset.metadata.result
            asset_id = recording_asset_id(asset)
            result_path = self._recording_result_path(asset)
            key = (info["day"], info["slot"], info["match"])
            groups.setdefault(key, []).append(
                {
                    "id": asset_id,
                    "filename": info["filename"],
                    "started_at": info["started_at"],
                    "rule": info["rule"],
                    "duration_seconds": None,
                    "project_id": None,
                    "kill": result.kill
                    if isinstance(result, BattleResult)
                    else None,
                    "death": result.death
                    if isinstance(result, BattleResult)
                    else None,
                    "special": result.special
                    if isinstance(result, BattleResult)
                    else None,
                    "result_url": f"/api/edit-projects/recordings/{asset_id}/result"
                    if result_path
                    else None,
                }
            )
        return [
            {
                "day": key[0],
                "slot": key[1],
                "match": key[2],
                "recordings": sorted(
                    items,
                    key=lambda item: (
                        item["started_at"] or "",
                        item["filename"],
                    ),
                ),
            }
            for key, items in sorted(
                groups.items(),
                key=lambda pair: tuple(value or "" for value in pair[0]),
                reverse=True,
            )
        ]

    async def render_recorded_group(
        self,
        group: list[VideoAsset],
        settings: EditCompositionSettings,
        target: Path,
        cancel_event: Event,
        decorated: Mapping[Path, Path],
    ) -> Timeline:
        timeline = await self.prepare.build(group, settings, self._presets())
        sources = {
            key: self.repository.asset_path(key)
            for key in timeline.asset_ids
            if not key.startswith("recording-")
        }
        sources.update(
            {
                recording_asset_id(item): decorated.get(item.video, item.video)
                for item in group
            }
        )
        await self.renderer.render(
            timeline, sources, target, cancel_event=cancel_event
        )
        return timeline

    def _public_asset(
        self, item: dict[str, Any], url: str | None = None
    ) -> dict[str, Any]:
        return {
            "id": item["id"],
            "name": item["name"],
            "kind": item["kind"],
            "duration_seconds": item["duration_seconds"],
            "url": url or f"/api/edit-projects/assets/{item['id']}/file",
        }

    def list_assets(self) -> list[dict[str, Any]]:
        return [
            self._public_asset(item) for item in self.repository.list_assets()
        ]

    async def add_asset(self, name: str, source: BinaryIO) -> dict[str, Any]:
        suffix = Path(name).suffix.lower()
        kind = (
            {
                ".mp4": "video",
                ".mov": "video",
                ".mkv": "video",
                ".webm": "video",
                ".png": "image",
                ".jpg": "image",
                ".jpeg": "image",
                ".webp": "image",
                ".mp3": "audio",
                ".wav": "audio",
                ".m4a": "audio",
                ".ogg": "audio",
                ".flac": "audio",
            }
        ).get(suffix)
        if not kind:
            raise ValueError(
                "対応する画像・動画・音声ファイルを選んでください"
            )
        asset_id = uuid.uuid4().hex
        asset: dict[str, Any] = {
            "version": 1,
            "id": asset_id,
            "name": Path(name).name,
            "suffix": suffix,
            "kind": kind,
            "duration_seconds": 0.0,
        }
        path = await asyncio.to_thread(
            self.repository.save_asset, asset, source
        )
        try:
            asset["duration_seconds"] = await self.repository.probe_asset(
                path, kind
            )
            # 保存メタデータの更新も同じ原子書き込みを使用する。
            self.repository.update_asset(asset)
        except BaseException:
            await asyncio.shield(
                asyncio.to_thread(self.repository.delete_asset, asset_id)
            )
            raise
        return self._public_asset(asset)

    def _public(self, project: dict[str, Any]) -> dict[str, Any]:
        assets = {
            item["id"]: self._public_asset(item)
            for item in self.repository.list_assets()
        }
        for item in self.recordings.list_recordings():
            if recording_asset_id(item) not in {
                battle["id"] for battle in project["battles"]
            }:
                continue
            asset_id = recording_asset_id(item)
            assets[asset_id] = self._public_asset(
                {
                    "id": asset_id,
                    "name": item.video.name,
                    "kind": "video",
                    "duration_seconds": next(
                        battle.get("duration_seconds", 0.0)
                        for battle in project["battles"]
                        if battle["id"] == asset_id
                    ),
                },
                f"/api/edit-projects/{project['id']}/recordings/{asset_id}",
            )
        output = project["output"]
        result = {
            key: project[key]
            for key in (
                "id",
                "title",
                "revision",
                "completed",
                "autosave",
                "keep_recordings",
                "timeline",
                "timeline_edited",
                "battles",
            )
        }
        by_id = {
            recording_asset_id(item): item
            for item in self.recordings.list_recordings()
        }
        result["battles"] = [
            {**battle, **self._recording_details(by_id.get(battle["id"]))}
            for battle in project["battles"]
        ]
        result["preserve_recordings"] = project.get(
            "preserve_recordings", False
        )
        result["assets"] = list(assets.values())
        result["output"] = (
            {
                **output,
                "url": f"/api/edit-projects/{project['id']}/outputs/{output['id']}",
                "subtitle_url": f"/api/edit-projects/{project['id']}/outputs/{output['id']}/subtitle"
                if output.get("subtitle_mode") == "separate"
                else None,
            }
            if output
            else None
        )
        return result

    def recording_path(
        self, project_id: str, asset_id: str, *, thumbnail: bool = False
    ) -> Path:
        for asset in self.recordings.list_recordings():
            if (
                recording_asset_id(asset) == asset_id
                and asset.metadata is not None
            ):
                path = asset.thumbnail if thumbnail else asset.video
                if path is not None and path.is_file():
                    return self._safe_recording_path(path)
        raise FileNotFoundError("録画が見つかりません")

    async def preview_path(self, source: Path) -> Path:
        if self.video_preview_service is None or source.suffix.lower() not in {
            ".mp4",
            ".mkv",
        }:
            return source
        return await self.video_preview_service.prepare(source)

    def asset_path(self, asset_id: str) -> Path:
        path = self.repository.asset_path(asset_id)
        if not path.is_file():
            raise FileNotFoundError("素材が見つかりません")
        return path

    async def waveform(self, project_id: str, asset_id: str) -> list[float]:
        if asset_id.startswith("recording-"):
            path = self.recording_path(project_id, asset_id)
        else:
            asset = self.repository.get_asset(asset_id)
            path = self.asset_path(asset_id)
            if asset["kind"] == "image":
                return []
        if self.waveform_extractor is None:
            raise RuntimeError("波形表示を利用できません")
        return await self.waveform_extractor.extract(path)

    def _output_info(self, project_id: str, output_id: str) -> dict[str, Any]:
        project = self.repository.get_project(project_id)
        output = project["output"]
        if output and output["id"] == output_id:
            return output
        for entry in project.get("past_outputs", []):
            if entry["id"] == output_id:
                return entry
        raise FileNotFoundError("書き出し結果が見つかりません")

    def output_path(
        self, project_id: str, output_id: str, *, subtitle: bool = False
    ) -> Path:
        output = self._output_info(project_id, output_id)
        path = self.repository.output_path(project_id, output_id)
        if subtitle:
            if output.get("subtitle_mode") != "separate":
                raise FileNotFoundError("字幕が見つかりません")
            path = path.with_suffix(".srt")
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError("書き出し結果が見つかりません")
        return path

    def output_filename(
        self, project_id: str, output_id: str, *, subtitle: bool = False
    ) -> str:
        output = self._output_info(project_id, output_id)
        name = output.get("filename", "video.mp4")
        return str(Path(name).with_suffix(".srt")) if subtitle else name

    def _sources(
        self, project: dict[str, Any], timeline: Timeline
    ) -> dict[str, Path]:
        recordings = {
            recording_asset_id(item): item.video
            for item in self._group(project)
        }
        available = self._assets()
        result = {}
        for asset_id in timeline.asset_ids:
            if asset_id in recordings:
                path = recordings[asset_id]
            elif asset_id in available:
                path = self.repository.asset_path(asset_id)
            else:
                raise ValueError(f"素材が見つかりません: {asset_id}")
            if not path.is_file():
                raise ValueError(f"素材が見つかりません: {asset_id}")
            result[asset_id] = path
        return result

    async def export(
        self,
        project_id: str,
        revision: int,
        filename: str,
        width: int,
        height: int,
        fps: int,
        crf: int,
        subtitle_mode: Literal["separate", "burn", "none"],
    ) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            if (
                project["output"]
                and project["output"].get("upload_status") == "unknown"
            ):
                raise ProjectConflict(
                    "前回のアップロード結果を YouTube Studio で確認してください"
                )
            if Path(
                filename
            ).name != filename or not filename.lower().endswith(".mp4"):
                raise ValueError("MP4 のファイル名を指定してください")
            if not 0 <= crf <= 51:
                raise ValueError("画質を確認してください")
            timeline = decode_timeline(project["timeline"])
            if not timeline.duration_frames:
                raise ValueError("書き出すクリップがありません")
            if fps != timeline.fps:
                timeline = self._resample(timeline, fps)
            timeline = replace(timeline, width=width, height=height)
            sources = self._sources(project, timeline)
            output_id = uuid.uuid4().hex
            target = self.repository.output_path(project_id, output_id)
            try:
                await self.renderer.render(
                    timeline,
                    sources,
                    target,
                    crf=crf,
                    burn_captions=subtitle_mode == "burn",
                )
                if self.subtitle_processor is not None:
                    await self.subtitle_processor.embed_timeline_captions(
                        target, timeline, write_sidecar=False
                    )
                if subtitle_mode == "separate":
                    from splat_replay.application.services.editing.subtitle_processor import (
                        timeline_srt,
                    )

                    target.with_suffix(".srt").write_text(
                        timeline_srt(timeline), encoding="utf-8"
                    )
                if project["output"]:
                    project.setdefault("past_outputs", []).append(
                        project["output"]
                    )
                project["output"] = {
                    "id": output_id,
                    "revision": revision,
                    "uploaded": False,
                    "filename": filename,
                    "subtitle_mode": subtitle_mode,
                }
                self.repository.save_project(project)
            except BaseException:
                target.unlink(missing_ok=True)
                target.with_suffix(".srt").unlink(missing_ok=True)
                raise
            return self._public(project)

    @staticmethod
    def _resample(timeline: Timeline, fps: int) -> Timeline:
        if not 1 <= fps <= 120:
            raise ValueError("フレームレートを確認してください")

        def frame(value: int) -> int:
            return round(value * fps / timeline.fps)

        tracks = []
        for track in timeline.tracks:
            clips = []
            for clip in track.clips:
                start, end = frame(clip.start_frame), frame(clip.end_frame)
                duration = end - start
                if duration <= 0:
                    raise ValueError(
                        "出力フレームレートでは短すぎるクリップがあります"
                    )
                boundaries = [0]
                for segment in clip.speed_segments:
                    boundaries.append(boundaries[-1] + segment.duration_frames)
                segments = tuple(
                    replace(
                        segment,
                        duration_frames=frame(boundaries[index + 1])
                        - frame(boundaries[index]),
                    )
                    for index, segment in enumerate(clip.speed_segments)
                )
                if segments:
                    segments = (
                        *segments[:-1],
                        replace(
                            segments[-1],
                            duration_frames=duration
                            - sum(
                                item.duration_frames for item in segments[:-1]
                            ),
                        ),
                    )
                transition = (
                    replace(
                        clip.transition,
                        duration_frames=frame(clip.transition.duration_frames),
                    )
                    if clip.transition
                    else None
                )
                clips.append(
                    replace(
                        clip,
                        start_frame=start,
                        duration_frames=duration,
                        source_frame=frame(clip.source_frame),
                        speed_segments=segments,
                        fade_in_frames=frame(clip.fade_in_frames),
                        fade_out_frames=frame(clip.fade_out_frames),
                        keyframes=tuple(
                            replace(key, frame=frame(key.frame))
                            for key in clip.keyframes
                        ),
                        transition=transition,
                    )
                )
            tracks.append(replace(track, clips=tuple(clips)))
        return replace(
            timeline,
            fps=fps,
            tracks=tuple(tracks),
            captions=tuple(
                replace(
                    caption,
                    start_frame=frame(caption.start_frame),
                    end_frame=frame(caption.end_frame),
                )
                for caption in timeline.captions
            ),
        )

    async def upload(
        self,
        project_id: str,
        revision: int,
        title: str,
        privacy_status: Literal["private", "unlisted", "public"],
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            output = project["output"]
            if not output or output["revision"] != revision:
                raise ProjectConflict("最新の編集内容を書き出してください")
            if output["uploaded"]:
                raise ProjectConflict("この書き出し結果はアップロード済みです")
            if output.get("upload_status") == "unknown":
                raise ProjectConflict(
                    "前回のアップロード結果が不明です。YouTube Studio で確認してください"
                )
            settings = self.config.get_upload_settings()
            description = ""
            if (
                self.title_generator is not None
                and project.get("day")
                and project.get("slot")
            ):
                timeline = decode_timeline(project["timeline"])
                group = self._group(project, selected=True)
                starts: dict[Path, float] = {}
                for asset in group:
                    frames = [
                        clip.start_frame
                        for track in timeline.tracks
                        for clip in track.clips
                        if clip.asset_id == recording_asset_id(asset)
                    ]
                    if frames:
                        starts[asset.video] = min(frames) / timeline.fps
                group = sorted(
                    (asset for asset in group if asset.video in starts),
                    key=lambda asset: starts[asset.video],
                )
                if group:
                    _, description = await self.title_generator.generate(
                        group,
                        date.fromisoformat(project["day"]),
                        time.fromisoformat(project["slot"]),
                        chapter_starts=starts,
                    )
            output_path = self.output_path(project_id, output["id"])
            sidecar = output_path.with_suffix(".srt")
            caption = (
                Caption(sidecar, settings.caption_name)
                if output.get("subtitle_mode") == "separate"
                and sidecar.is_file()
                else None
            )
            thumbnail = next(
                (
                    item.thumbnail
                    for item in self._group(project, selected=True)
                    if item.thumbnail and item.thumbnail.is_file()
                ),
                None,
            )
            if thumbnail is not None:
                self._safe_recording_path(thumbnail)
            output["upload_status"] = "unknown"
            self.repository.save_project(project)
            try:
                await asyncio.to_thread(
                    self.upload_port.upload,
                    output_path,
                    title,
                    description,
                    settings.tags if tags is None else tags,
                    privacy_status,
                    thumb=thumbnail,
                    caption=caption,
                    playlist_id=settings.playlist_id,
                )
                output["uploaded"] = True
                output["upload_status"] = "uploaded"
                self.repository.save_project(project)
            except Exception as exc:
                raise UploadUncertain(
                    "アップロード結果を確認できません。YouTube Studio で確認してください"
                ) from exc
            return self._public(project)

    async def resolve_upload(
        self, project_id: str, revision: int, uploaded: bool
    ) -> dict[str, Any]:
        async with self._lock:
            project = self._workspace_revision(revision)
            output = project["output"]
            if not output or output.get("upload_status") != "unknown":
                raise ProjectConflict("確認が必要なアップロードはありません")
            output["uploaded"] = uploaded
            output["upload_status"] = (
                "uploaded" if uploaded else "not_uploaded"
            )
            self.repository.save_project(project)
            return self._public(project)

    def get_settings(self) -> dict[str, Any]:
        settings = getattr(
            self.config.get_video_edit_settings(), "composition", None
        )
        if not isinstance(settings, EditCompositionSettings):
            raise RuntimeError("編集構成の設定を読み取れません")
        return settings.dict()

    def update_settings(
        self, settings: EditCompositionSettings
    ) -> dict[str, Any]:
        if (
            settings.death_mode != "keep"
            and self.prepare.death_detector is None
        ):
            raise ValueError("デス区間の自動検出は現在利用できません")
        self.settings_service.update_sections(
            [{"id": "video_edit", "values": {"composition": settings.dict()}}]
        )
        return settings.dict()

    def upload_settings(self) -> dict[str, Any]:
        return {
            "privacy_status": self.config.get_upload_settings().privacy_status,
            "tags": self.config.get_upload_settings().tags,
        }
