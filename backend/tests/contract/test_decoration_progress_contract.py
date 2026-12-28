"""演出の途中の状況を返す API の形と、返してよい絵の範囲を守る。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from splat_replay.application.interfaces.decoration_progress import (
    DecorationCard,
    DecorationFrame,
    DecorationSnapshot,
)
from splat_replay.application.services.editing.decoration_board import (
    DecorationBoard,
)
from splat_replay.interface.web.routers.decoration import (
    create_decoration_router,
)
from splat_replay.interface.web.server import WebAPIServer


def test_status_and_only_finished_pictures_are_served(tmp_path: Path) -> None:
    board = DecorationBoard()
    app = FastAPI()
    server = cast(WebAPIServer, SimpleNamespace(decoration_board=board))
    app.include_router(create_decoration_router(server))
    client = TestClient(app)
    assert client.get("/api/progress/decoration").json() == {"active": False}

    (tmp_path / "decorated-30.jpg").write_bytes(b"jpg")
    (tmp_path / "decorated-90.jpg").write_bytes(b"jpg")
    board.begin(["recorded/a.mkv"])
    board.start_match(0)
    board.update(
        DecorationSnapshot(
            "drawing",
            1,
            2,
            (DecorationFrame(30, 0.5, True), DecorationFrame(90, 1.5)),
            (DecorationCard("finish", "勝ち！", 1, 30),),
        ),
        tmp_path,
    )

    body = client.get("/api/progress/decoration").json()
    token = body["token"]
    assert body["matches"] == [
        {
            "video_id": "recorded/a.mkv",
            "status": "active",
            "phase": "drawing",
            "done": 1,
            "total": 2,
            "frames": [
                {"number": 30, "seconds": 0.5, "ready": True},
                {"number": 90, "seconds": 1.5, "ready": False},
            ],
            "cards": [
                {"kind": "finish", "label": "勝ち！", "count": 1, "frame": 30}
            ],
        }
    ]
    base = f"/api/progress/decoration/{token}/matches/0"
    assert client.get(f"{base}/decorated/30").content == b"jpg"
    assert client.get(f"{base}/decorated/90").status_code == 404
    old = "/api/progress/decoration/x/matches/0/decorated/30"
    assert client.get(old).status_code == 404

    board.clear()
    assert client.get(f"{base}/decorated/30").status_code == 404
