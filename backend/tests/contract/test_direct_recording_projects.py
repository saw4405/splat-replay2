"""録画を直接編集する API の契約。"""

import asyncio
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from splat_replay.application.use_cases.assets.delete_recorded_video import (
    DeleteRecordedVideoUseCase,
    RecordingInEditingProjectError,
)
from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.application.services.editing.prepare_timeline import (
    PrepareTimeline,
    recording_asset_id,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.domain.models import RecordingMetadata, VideoAsset
from splat_replay.domain.models.match import Match
from splat_replay.domain.models.result import BattleResult
from splat_replay.domain.models.rule import Rule
from splat_replay.infrastructure.adapters.storage.editing_projects import (
    FileEditingProjectRepository,
)
from splat_replay.interface.web.routers.editing_projects import (
    create_editing_projects_router,
)

pytestmark = pytest.mark.contract


def test_direct_editing_groups_claims_and_preserves_recordings(
    tmp_path: Path,
) -> None:
    def make_asset(
        name: str, started: datetime | None, rule: Rule
    ) -> VideoAsset:
        video = tmp_path / name
        video.write_bytes(name.encode())
        subtitle = video.with_suffix(".srt")
        subtitle.write_text("subtitle")
        metadata = RecordingMetadata(
            started_at=started,
            result=BattleResult(Match.X, rule, None, 1, 2, 3),
        )
        return VideoAsset(video, metadata=metadata)

    first = make_asset(
        "first.mkv", datetime(2026, 11, 18, 23, 30), Rule.SPLAT_ZONES
    )
    second = make_asset(
        "second.mkv", datetime(2026, 11, 19, 0, 30), Rule.RAINMAKER
    )
    unknown = replace(
        make_asset("unknown.mkv", None, Rule.SPLAT_ZONES),
        metadata=RecordingMetadata(),
    )
    thumbnail = tmp_path / "first.png"
    thumbnail.write_bytes(b"result image")
    first = replace(first, thumbnail=thumbnail)
    unsafe_target = tmp_path / "private.png"
    unsafe_target.write_bytes(b"private image")
    unsafe_link = tmp_path / "second.png"
    unsafe_link.symlink_to(unsafe_target)
    second = replace(second, thumbnail=unsafe_link)
    missing_meta = tmp_path / "active.mkv"
    missing_meta.write_bytes(b"active")
    assets = [second, first, unknown, VideoAsset(missing_meta)]
    recordings = MagicMock()
    recordings.list_recordings.return_value = assets
    recordings.get_recorded_dir.return_value = tmp_path
    editor = MagicMock()
    editor.get_video_length = AsyncMock(return_value=1.0)
    settings = EditCompositionSettings(autosave=True, death_mode="cut")
    config = MagicMock()
    config.get_behavior_settings.return_value.manual_editing = True
    config.get_video_edit_settings.return_value = SimpleNamespace(
        composition=settings
    )
    config.get_video_storage_settings.return_value = SimpleNamespace(
        keep_recordings_after_edit=False
    )
    config.get_upload_settings.return_value = SimpleNamespace(
        privacy_status="private",
        tags=["default"],
        playlist_id="",
        caption_name="字幕",
    )
    renderer = MagicMock()

    async def render(
        _timeline: object, _sources: object, target: Path, **_kwargs: object
    ) -> None:
        target.write_bytes(b"output")

    renderer.render = AsyncMock(side_effect=render)
    upload = MagicMock()
    title_generator = MagicMock()
    service = EditingProjectsService(
        config,
        FileEditingProjectRepository(tmp_path / "projects"),
        PrepareTimeline(editor, MagicMock()),
        renderer,
        editor,
        upload,
        MagicMock(),
        recordings,
        title_generator=title_generator,
    )
    app = FastAPI()
    app.include_router(create_editing_projects_router(service))
    original = {path: path.read_bytes() for path in tmp_path.glob("*.mkv")} | {
        path: path.read_bytes() for path in tmp_path.glob("*.srt")
    }
    with TestClient(app, raise_server_exceptions=False) as client:
        groups = client.get("/api/edit-projects/recording-groups").json()[
            "groups"
        ]
        known = next(g for g in groups if g["day"] == "2026-11-18")
        assert known["slot"] == "23:00:00" and known["match"] == "Xマッチ"
        assert [item["filename"] for item in known["recordings"]] == [
            "first.mkv",
            "second.mkv",
        ]
        assert {item["rule"] for item in known["recordings"]} == {
            "ガチエリア",
            "ガチホコ",
        }
        assert (
            next(g for g in groups if g["day"] is None)["recordings"][0][
                "filename"
            ]
            == "unknown.mkv"
        )
        first_row, second_row = known["recordings"]
        assert (
            first_row["kill"],
            first_row["death"],
            first_row["special"],
        ) == (1, 2, 3)
        assert first_row["result_url"] is not None
        assert client.get(first_row["result_url"]).content == b"result image"
        assert second_row["result_url"] is None
        assert (
            client.get(
                f"/api/edit-projects/recordings/{recording_asset_id(second)}/result"
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/api/edit-projects/recordings/not-found/result"
            ).status_code
            == 404
        )
        unknown_row = next(g for g in groups if g["day"] is None)[
            "recordings"
        ][0]
        assert (
            unknown_row["kill"],
            unknown_row["death"],
            unknown_row["special"],
            unknown_row["result_url"],
        ) == (None, None, None, None)
        unsafe_link.unlink()
        second = replace(second, thumbnail=None)
        assets[0] = second
        editor.get_video_length.assert_not_called()
        ids = [
            recording_asset_id(first),
            recording_asset_id(second),
            recording_asset_id(unknown),
        ]
        url = "/api/edit-projects/workspace"
        empty = client.get(url).json()
        assert empty["battles"] == [] and empty["revision"] == 1
        draft = dict(
            revision=1,
            title="題",
            timeline=empty["timeline"],
            selected_ids=ids,
        )
        response = client.post(
            url + "/preview", json={**draft, "previous_selected_ids": []}
        )
        assert response.status_code == 200, response.text
        project = response.json()
        assert [
            clip["asset_id"]
            for clip in project["timeline"]["tracks"][0]["clips"]
        ] == [ids[2], ids[0], ids[1]]
        edited = project["timeline"]
        earliest, middle, last = edited["tracks"][0]["clips"]
        middle["start_frame"] = 20
        middle["transition"] = {"kind": "fade", "duration_frames": 40}
        last["start_frame"] = 40
        last["transition"] = {"kind": "fade", "duration_frames": 40}
        last["name"] = "改名したクリップ"
        edited["captions"] = [
            {
                "id": "from-middle",
                "start_frame": 20,
                "end_frame": 30,
                "text": "録画字幕",
                "clip_id": middle["id"],
            },
            {
                "id": "custom",
                "start_frame": 21,
                "end_frame": 31,
                "text": "独立字幕",
                "clip_id": None,
            },
        ]
        remaining = [ids[2], ids[1]]
        response = client.post(
            url + "/preview",
            json={
                **draft,
                "timeline": edited,
                "previous_selected_ids": ids,
                "selected_ids": remaining,
            },
        )
        assert response.status_code == 200, response.text
        reduced = response.json()["timeline"]
        kept = reduced["tracks"][0]["clips"]
        assert kept[0] == earliest
        assert kept[1]["name"] == last["name"] and kept[1]["start_frame"] == 40
        assert kept[1]["transition"]["duration_frames"] == 20
        assert reduced["captions"] == edited["captions"][1:]
        invalid = client.put(
            url, json={**draft, "timeline": edited, "selected_ids": remaining}
        )
        assert invalid.status_code == 400
        response = client.post(
            url + "/preview",
            json={
                **draft,
                "timeline": reduced,
                "previous_selected_ids": remaining,
            },
        )
        assert response.status_code == 200, response.text
        project = response.json()
        restored = project["timeline"]["tracks"][0]["clips"]
        assert restored[:2] == kept and restored[2]["asset_id"] == ids[0]
        assert restored[2]["start_frame"] == 100
        assert service.manual_recordings() == set()
        assert client.get(url).json() == empty
        response = client.put(
            url, json={**draft, "timeline": project["timeline"]}
        )
        assert response.status_code == 200, response.text
        assert response.json()["revision"] == 2
        assert service.manual_recordings() == {
            first.video,
            second.video,
            unknown.video,
        }
        assert client.get(url).json() == response.json()
        settings.autosave = False
        assert client.get(url).json()["autosave"] is False
        assert service.claimed_recordings() == {
            first.video,
            second.video,
            unknown.video,
        }
        delete = DeleteRecordedVideoUseCase(
            recordings, MagicMock(), tmp_path, service
        )
        with pytest.raises(RecordingInEditingProjectError):
            asyncio.run(delete.execute(first.video.name))
        recordings.delete_recording.assert_not_called()
        url = "/api/edit-projects/" + project["id"]
        export = client.post(
            url + "/export",
            json={
                "revision": 2,
                "filename": "video.mp4",
                "width": 1920,
                "height": 1080,
                "fps": 60,
                "crf": 20,
                "subtitle_mode": "none",
            },
        )
        assert export.status_code == 200, export.text
        for tags, expected in [
            (None, ["default"]),
            ([], []),
            (["custom"], ["custom"]),
        ]:
            body = {"revision": 2, "title": "題", "privacy_status": "private"}
            if tags is not None:
                body["tags"] = tags
            result = client.post(url + "/upload", json=body)
            assert result.status_code == 200, result.text
            assert upload.upload.call_args.args[3] == expected
            if tags != ["custom"]:
                assert (
                    client.post(
                        url + "/export",
                        json={
                            "revision": 2,
                            "filename": "video.mp4",
                            "width": 1920,
                            "height": 1080,
                            "fps": 60,
                            "crf": 20,
                            "subtitle_mode": "none",
                        },
                    ).status_code
                    == 200
                )
        title_generator.generate.assert_not_called()
        assert (
            client.post(url + "/reset", json={"revision": 2}).status_code
            == 200
        )
        assert service.claimed_recordings() == set()
        recordings.delete_recording.assert_not_called()
        assert service.manual_recordings() == {
            first.video,
            second.video,
            unknown.video,
        }
        recordings.retain_recording.assert_not_called()
        assert {path: path.read_bytes() for path in original} == original
