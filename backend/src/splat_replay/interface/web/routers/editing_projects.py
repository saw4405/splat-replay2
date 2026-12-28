"""手動編集プロジェクトの HTTP 境界。"""

from __future__ import annotations

import asyncio
import mimetypes
from collections.abc import Callable, Coroutine
from typing import Any, Literal
from tempfile import TemporaryFile
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, ValidationError
from starlette.requests import Request
from starlette.responses import Response

from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
    ProjectConflict,
    UploadUncertain,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings


class ProjectRoute(APIRoute):
    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except UploadUncertain as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except TimeoutError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="波形の取得が時間内に完了しませんでした",
                ) from exc
            except ProjectConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (ValueError, ValidationError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        return wrapped


class SaveRequest(BaseModel):
    revision: int = Field(ge=1)
    title: str = Field(max_length=500)
    timeline: dict[str, Any]


class RevisionRequest(BaseModel):
    revision: int = Field(ge=1)


class WorkspaceSave(SaveRequest):
    selected_ids: list[str]


class WorkspacePreview(WorkspaceSave):
    previous_selected_ids: list[str]


class ResolveUploadRequest(RevisionRequest):
    uploaded: bool


class ExportRequest(RevisionRequest):
    filename: str
    width: int = Field(ge=2, le=7680)
    height: int = Field(ge=2, le=7680)
    fps: int = Field(ge=1, le=120)
    crf: int = Field(ge=0, le=51)
    subtitle_mode: Literal["separate", "burn", "none"]


class UploadRequest(RevisionRequest):
    title: str = Field(min_length=1, max_length=100)
    privacy_status: Literal["private", "unlisted", "public"]
    tags: list[str] | None = None


def create_editing_projects_router(
    service: EditingProjectsService,
) -> APIRouter:
    router = APIRouter(
        prefix="/api/edit-projects",
        tags=["editing-projects"],
        route_class=ProjectRoute,
    )

    @router.get("/workspace")
    async def workspace() -> dict[str, Any]:
        return await service.get_workspace()

    @router.put("/workspace")
    async def save_workspace(request: WorkspaceSave) -> dict[str, Any]:
        return await service.update_workspace(**request.dict())

    @router.post("/workspace/preview")
    async def preview_workspace(request: WorkspacePreview) -> dict[str, Any]:
        return await service.update_workspace(**request.dict())

    @router.post("/workspace/reset")
    async def reset_workspace(request: RevisionRequest) -> dict[str, Any]:
        return await service.reset_workspace(request.revision)

    @router.delete("/workspace/recordings/{asset_id}")
    async def delete_recording(
        asset_id: str, revision: int = Query(ge=1)
    ) -> dict[str, Any]:
        return await service.delete_workspace_recording(asset_id, revision)

    @router.get("/recording-groups")
    async def recording_groups() -> dict[str, Any]:
        return {"groups": await service.recording_groups()}

    @router.get("/recordings/{asset_id}/result")
    async def recording_result(asset_id: str) -> FileResponse:
        path = service.recording_result_path(asset_id)
        return FileResponse(
            path,
            media_type=mimetypes.guess_type(path.name)[0]
            or "application/octet-stream",
        )

    @router.get("/assets")
    async def assets() -> dict[str, Any]:
        return {"assets": service.list_assets()}

    @router.post("/assets")
    async def add_asset(request: Request) -> dict[str, Any]:
        name = unquote(request.headers.get("x-filename", ""))
        with TemporaryFile() as source:
            async for chunk in request.stream():
                await asyncio.to_thread(source.write, chunk)
            source.seek(0)
            return await service.add_asset(name, source)

    @router.get("/assets/{asset_id}/file")
    async def asset_file(asset_id: str) -> FileResponse:
        path = service.asset_path(asset_id)
        media_type = mimetypes.guess_type(path.name)[0] or ""
        if media_type.startswith("video/"):
            path = await service.preview_path(path)
        return FileResponse(
            path,
            media_type=mimetypes.guess_type(path.name)[0]
            or "application/octet-stream",
        )

    @router.get("/settings")
    async def get_settings() -> dict[str, Any]:
        return service.get_settings()

    @router.put("/settings")
    async def put_settings(
        settings: EditCompositionSettings,
    ) -> dict[str, Any]:
        return service.update_settings(settings)

    @router.get("/upload-settings")
    async def upload_settings() -> dict[str, Any]:
        return service.upload_settings()

    @router.get("/capabilities")
    async def capabilities() -> dict[str, bool]:
        return {
            "automatic_death_detection": service.prepare.death_detector
            is not None
        }

    @router.get("/workspace/waveform/{asset_id}")
    async def waveform(asset_id: str) -> dict[str, list[float]]:
        return {"peaks": await service.waveform("workspace", asset_id)}

    @router.post("/workspace/export")
    async def export(request: ExportRequest) -> dict[str, Any]:
        return await service.export("workspace", **request.dict())

    @router.post("/workspace/upload")
    async def upload(request: UploadRequest) -> dict[str, Any]:
        return await service.upload("workspace", **request.dict())

    @router.post("/workspace/upload/resolve")
    async def resolve_upload(request: ResolveUploadRequest) -> dict[str, Any]:
        return await service.resolve_upload(
            "workspace", request.revision, request.uploaded
        )

    @router.get("/workspace/recordings/{asset_id}")
    async def recording(asset_id: str) -> FileResponse:
        path = await service.preview_path(
            service.recording_path("workspace", asset_id)
        )
        return FileResponse(
            path,
            media_type=mimetypes.guess_type(path.name)[0]
            or "application/octet-stream",
        )

    @router.get("/workspace/recordings/{asset_id}/result")
    async def result(asset_id: str) -> FileResponse:
        path = service.recording_path("workspace", asset_id, thumbnail=True)
        return FileResponse(
            path,
            media_type=mimetypes.guess_type(path.name)[0]
            or "application/octet-stream",
        )

    @router.get("/{project_id}/outputs/{output_id}")
    async def output(project_id: str, output_id: str) -> FileResponse:
        return FileResponse(
            service.output_path(project_id, output_id),
            media_type="video/mp4",
            filename=service.output_filename(project_id, output_id),
        )

    @router.get("/{project_id}/outputs/{output_id}/subtitle")
    async def subtitle(project_id: str, output_id: str) -> FileResponse:
        path = service.output_path(project_id, output_id, subtitle=True)
        if not path.is_file():
            raise FileNotFoundError("字幕が見つかりません")
        return FileResponse(
            path,
            media_type="application/x-subrip",
            filename=service.output_filename(
                project_id, output_id, subtitle=True
            ),
        )

    return router
