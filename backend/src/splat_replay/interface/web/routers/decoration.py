"""演出を付けている途中の状況と、途中の絵を返すルーター。"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

if TYPE_CHECKING:
    from splat_replay.interface.web.server import WebAPIServer

# 1回の編集ごとに URL が変わるので、同じ URL の絵は変わらない
_HEADERS = {"Cache-Control": "private, max-age=3600, immutable"}


def _picture(path: Path | None) -> FileResponse:
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(path, media_type="image/jpeg", headers=_HEADERS)


def create_decoration_router(server: WebAPIServer) -> APIRouter:
    router = APIRouter(prefix="/api/progress/decoration", tags=["progress"])

    @router.get("")
    async def status() -> dict[str, object]:
        board = server.decoration_board
        return board.view() if board else {"active": False}

    @router.get("/{token}/matches/{index}/{variant}/{number}")
    async def frame(
        token: str,
        index: int,
        variant: Literal["raw", "decorated"],
        number: int,
    ) -> FileResponse:
        board = server.decoration_board
        return _picture(
            board.frame_image(token, index, variant, number) if board else None
        )

    @router.get("/{token}/thumbnail/{step}")
    async def thumbnail(token: str, step: int) -> FileResponse:
        board = server.decoration_board
        return _picture(board.thumbnail_image(token, step) if board else None)

    return router
