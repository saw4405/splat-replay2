"""手動編集リセットの永続化・出力保全・復旧の契約。"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.infrastructure.adapters.storage.editing_projects import (
    FileEditingProjectRepository,
)
from splat_replay.interface.web.routers.editing_projects import (
    create_editing_projects_router,
)

pytestmark = pytest.mark.contract


def test_reset_preserves_output_downloads_and_legacy_assets(
    tmp_path: Path,
) -> None:
    repo = FileEditingProjectRepository(tmp_path)
    config = MagicMock()
    config.get_video_edit_settings.return_value.composition = (
        EditCompositionSettings()
    )
    config.get_behavior_settings.return_value.manual_editing = True
    service = EditingProjectsService(
        config,
        repo,
        MagicMock(),
        MagicMock(),
        MagicMock(),
        MagicMock(),
        MagicMock(),
        MagicMock(),
    )
    app = FastAPI()
    app.include_router(create_editing_projects_router(service))
    url = "/api/edit-projects/workspace"
    output_id = "b" * 32
    with TestClient(app, raise_server_exceptions=False) as client:
        empty = client.get(url).json()
        draft = {
            "revision": 1,
            "title": "作業",
            "timeline": empty["timeline"],
            "selected_ids": [],
        }
        assert client.put(url, json=draft).status_code == 200
        project = repo.get_project("workspace")
        project["output"] = {
            "id": output_id,
            "revision": 2,
            "filename": "動画.mp4",
            "subtitle_mode": "separate",
            "upload_status": "unknown",
        }
        repo.save_project(project)
        for owner in ("workspace", "a" * 32):
            if owner != "workspace":
                repo.save_project({**project, "id": owner})
            path = repo.output_path(owner, output_id)
            path.write_bytes(b"movie")
            path.with_suffix(".srt").write_bytes(b"subs")
        assert (
            client.post(url + "/reset", json={"revision": 2}).status_code
            == 409
        )
        assert (
            client.post(
                url + "/upload/resolve", json={"revision": 2, "uploaded": True}
            ).status_code
            == 200
        )
        reset = client.post(url + "/reset", json={"revision": 2})
        assert reset.status_code == 200 and reset.json()["output"] is None
        for owner in ("workspace", "a" * 32):
            download = f"/api/edit-projects/{owner}/outputs/{output_id}"
            assert client.get(download).content == b"movie"
            assert client.get(download + "/subtitle").content == b"subs"
        subtitles = repo.output_path("workspace", output_id).with_suffix(
            ".srt"
        )
        subtitles.unlink()
        subtitles.symlink_to(repo.output_path("workspace", output_id))
        assert (
            client.get(f"{url}/outputs/{output_id}/subtitle").status_code
            == 404
        )
        assert client.delete(
            "/api/edit-projects/" + "a" * 32 + "?revision=2"
        ).status_code in (404, 405)
        assert repo.get_project("a" * 32)["title"] == "作業"
        config.get_behavior_settings.return_value.manual_editing = False
        assert (
            client.put(url, json={**draft, "revision": 3}).status_code == 409
        )
        assert client.get(url).json()["revision"] == 3
