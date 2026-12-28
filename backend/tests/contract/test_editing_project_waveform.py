"""編集素材の波形 API と実音声デコードの契約。"""

from io import BytesIO
from pathlib import Path
import math
import shutil
import subprocess
import struct
import wave
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from splat_replay.application.services.editing.prepare_timeline import (
    recording_asset_id,
)
from splat_replay.domain.models import RecordingMetadata, VideoAsset
from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
import splat_replay.infrastructure.adapters.storage.editing_projects as storage_module
import splat_replay.infrastructure.adapters.video.ffmpeg_waveform as waveform_module
from splat_replay.infrastructure.adapters.storage.editing_projects import (
    FileEditingProjectRepository,
)
from splat_replay.infrastructure.adapters.video.ffmpeg_waveform import (
    FfmpegWaveformExtractor,
)
from splat_replay.interface.web.routers.editing_projects import (
    create_editing_projects_router,
)

pytestmark = pytest.mark.contract


@pytest.mark.parametrize("windows", [False, True])
def test_waveform_preserves_source_time_and_restricts_asset_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    windows: bool,
) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg と FFprobe が必要です")
    monkeypatch.setattr(storage_module, "IS_WINDOWS", windows)
    monkeypatch.setattr(waveform_module, "IS_WINDOWS", windows)
    repo = FileEditingProjectRepository(tmp_path)
    project_id = "workspace"
    repo.save_project({"version": 1, "id": project_id, "battles": []})
    prepare = MagicMock()
    prepare.death_detector = None
    settings = MagicMock()
    recordings = MagicMock()
    service = EditingProjectsService(
        MagicMock(),
        repo,
        prepare,
        MagicMock(),
        MagicMock(),
        MagicMock(),
        settings,
        recordings,
        waveform_extractor=FfmpegWaveformExtractor(),
    )
    app = FastAPI()
    app.include_router(create_editing_projects_router(service))
    audio = BytesIO()
    rate = 48000
    with wave.open(audio, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(
            b"".join(
                struct.pack(
                    "<h",
                    0
                    if i < rate
                    else round(
                        16000 * math.sin(2 * math.pi * 6000 * i / rate)
                    ),
                )
                for i in range(rate * 2)
            )
        )
    silent_video = tmp_path / "silent.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=16x16:r=1:d=1",
            "-c:v",
            "mpeg4",
            "-y",
            str(silent_video),
        ],
        check=True,
        capture_output=True,
    )
    image = BytesIO()
    Image.new("RGB", (2, 2)).save(image, "PNG")
    with TestClient(app) as client:
        assert client.get("/api/edit-projects/capabilities").json() == {
            "automatic_death_detection": False
        }
        result = client.put(
            "/api/edit-projects/settings", json={"death_mode": "cut"}
        )
        assert result.status_code == 400
        settings.update_sections.assert_not_called()
        saved = client.post(
            "/api/edit-projects/assets",
            content=audio.getvalue(),
            headers={"x-filename": "sound.wav"},
        )
        assert saved.status_code == 200, saved.text
        image_asset = client.post(
            "/api/edit-projects/assets",
            content=image.getvalue(),
            headers={"x-filename": "still.png"},
        )
        assert image_asset.status_code == 200
        video_asset = client.post(
            "/api/edit-projects/assets",
            content=silent_video.read_bytes(),
            headers={"x-filename": "silent.mp4"},
        )
        assert video_asset.status_code == 200, video_asset.text
        prefix = f"/api/edit-projects/{project_id}/waveform/"
        result = client.get(prefix + saved.json()["id"])
        assert result.status_code == 200, result.text
        peaks = result.json()["peaks"]
        assert 0 < len(peaks) <= 512
        assert all(0 <= value <= 1 for value in peaks)
        assert max(peaks[: len(peaks) // 2 - 1]) < 0.01
        assert max(peaks[len(peaks) // 2 :]) > 0.4
        assert client.get(prefix + image_asset.json()["id"]).json() == {
            "peaks": []
        }
        assert client.get(prefix + video_asset.json()["id"]).json() == {
            "peaks": []
        }
        recording = VideoAsset(
            repo.asset_path(saved.json()["id"]), metadata=RecordingMetadata()
        )
        recordings.get_recorded_dir.return_value = tmp_path
        recordings.list_recordings.return_value = [recording]
        recording_id = recording_asset_id(recording)
        assert client.get(prefix + recording_id).json()["peaks"] == peaks
        assert client.get(prefix + "recording-unknown").status_code == 404
        assert (
            client.get(
                "/api/edit-projects/"
                + "b" * 32
                + "/waveform/"
                + saved.json()["id"]
            ).status_code
            == 404
        )
