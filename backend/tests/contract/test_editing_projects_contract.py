"""編集プロジェクトの HTTP・永続化・録画保護の契約。"""

import io
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from PIL import Image
from fastapi import FastAPI
from fastapi.testclient import TestClient

from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.application.services.editing.prepare_timeline import (
    recording_asset_id,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.domain.models.editing_timeline import (
    Timeline,
    TimelineClip,
    TimelineTrack,
)
from splat_replay.domain.models import RecordingMetadata, VideoAsset
from splat_replay.infrastructure.adapters.storage.editing_projects import (
    FileEditingProjectRepository,
)
from splat_replay.interface.web.routers.editing_projects import (
    create_editing_projects_router,
)

pytestmark = pytest.mark.contract


def test_projects_persist_conflicts_selection_export_and_completion(
    tmp_path: Path,
) -> None:
    source = tmp_path / "battle.mkv"
    source.write_bytes(b"recording")
    battle = VideoAsset(source, metadata=RecordingMetadata())
    current = [battle]
    recordings = MagicMock()
    recordings.list_recordings.side_effect = lambda: list(current)
    recordings.get_recorded_dir.return_value = tmp_path

    def delete(path: Path) -> bool:
        if path.exists():
            path.unlink()
            current.clear()
            raise RuntimeError("interrupted")
        return True

    recordings.delete_recording.side_effect = delete
    source_id = recording_asset_id(battle)
    timeline = Timeline(
        tracks=(
            TimelineTrack(
                "video",
                "映像",
                "video",
                (TimelineClip("clip", "試合", "video", 0, 60, source_id),),
            ),
        )
    )
    prepare = MagicMock()
    prepare.build = AsyncMock(return_value=timeline)
    editor = MagicMock()
    editor.get_video_length = AsyncMock(return_value=1.0)
    renderer = MagicMock()

    async def render(
        timeline: Timeline, sources: dict, target: Path, **kwargs: object
    ) -> None:
        assert sources[source_id] == source
        target.write_bytes(b"output")

    renderer.render = AsyncMock(side_effect=render)
    settings = EditCompositionSettings()
    config = MagicMock()
    config.get_behavior_settings.return_value.manual_editing = True
    config.get_video_storage_settings.return_value = SimpleNamespace(
        keep_recordings_after_edit=False
    )
    config.get_upload_settings.return_value = SimpleNamespace(
        privacy_status="private", tags=[], playlist_id="", caption_name="字幕"
    )
    config.get_video_edit_settings.return_value = SimpleNamespace(
        composition=settings
    )
    repo = FileEditingProjectRepository(tmp_path / "projects")
    upload = MagicMock()
    service = EditingProjectsService(
        config,
        repo,
        prepare,
        renderer,
        editor,
        upload,
        MagicMock(),
        recordings,
    )
    app = FastAPI()
    app.include_router(create_editing_projects_router(service))
    with TestClient(app, raise_server_exceptions=False) as client:
        url = "/api/edit-projects/workspace"
        empty = client.get(url).json()
        draft = {
            "revision": 1,
            "title": "題",
            "timeline": asdict(timeline),
            "selected_ids": [source_id],
        }
        saved = client.put(url, json=draft)
        assert saved.status_code == 200, saved.text
        assert client.put(url, json=draft).status_code == 409
        assert service.claimed_recordings() == {source}
        assert (
            client.get(
                saved.json()["assets"][0]["url"],
                headers={"Range": "bytes=0-2"},
            ).content
            == b"rec"
        )
        assert empty["battles"] == []
        response = client.post(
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
        assert response.status_code == 200, response.text
        assert (
            client.get(response.json()["output"]["url"]).content == b"output"
        )
        assert upload.upload.call_count == 0
        assert (
            client.post(
                url + "/upload",
                json={
                    "revision": 3,
                    "title": "題",
                    "privacy_status": "private",
                },
            ).status_code
            == 409
        )
        upload.upload.side_effect = RuntimeError("outcome unknown")
        body = {"revision": 2, "title": "題", "privacy_status": "private"}
        assert client.post(url + "/upload", json=body).status_code == 503
        assert client.post(url + "/upload", json=body).status_code == 409
        assert upload.upload.call_count == 1
        assert (
            client.post(
                url + "/upload/resolve",
                json={"revision": 2, "uploaded": False},
            ).status_code
            == 200
        )
        upload.upload.side_effect = None
        assert client.post(url + "/upload", json=body).status_code == 200
        assert upload.upload.call_count == 2
        deletion = url + f"/recordings/{source_id}?revision=2"
        assert client.delete(deletion).status_code == 500
        recovered = client.get(url)
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["battles"] == []
        assert recovered.json()["output"]["uploaded"]
        assert not source.exists()
        assert service.claimed_recordings() == set()
        image = io.BytesIO()
        Image.new("RGB", (2, 2)).save(image, format="PNG")
        first = client.post(
            "/api/edit-projects/assets",
            content=image.getvalue(),
            headers={"x-filename": "same.png"},
        )
        second = client.post(
            "/api/edit-projects/assets",
            content=image.getvalue(),
            headers={"x-filename": "same.png"},
        )
        assert first.status_code == second.status_code == 200
        assert first.json()["id"] != second.json()["id"]
        assert client.get(first.json()["url"]).content == image.getvalue()
        assert (
            client.post(
                "/api/edit-projects/assets",
                content=b"<svg/>",
                headers={"x-filename": "fake.png"},
            ).status_code
            == 400
        )
        assert (
            len(client.get("/api/edit-projects/assets").json()["assets"]) == 2
        )
