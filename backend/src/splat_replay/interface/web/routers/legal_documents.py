"""収録済みのライセンス通知文書だけを読み取り配信する。"""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import FileResponse

from splat_replay.interface.web.schemas.legal import LegalDocumentItem

_TEXT_SUFFIXES = frozenset({"", ".apache2", ".md", ".mit", ".rst", ".txt"})
_NOTICE_NAME_PARTS = ("license", "licence", "copying", "notice")


def _legal_root(project_root: Path) -> Path | None:
    for candidate in (
        project_root / "backend" / "packaging" / "legal",
        project_root / "legal",
    ):
        if candidate.is_symlink() or not candidate.is_dir():
            continue
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(project_root.resolve(strict=True))
        except (OSError, RuntimeError, ValueError):
            continue
        return candidate
    return None


def _is_notice_text(relative_path: PurePosixPath) -> bool:
    if relative_path.as_posix() in {"LICENSE", "NOTICE_INDEX.md"}:
        return True
    if len(relative_path.parts) < 3 or relative_path.parts[0] != "third_party":
        return False
    name = relative_path.name.lower()
    return relative_path.suffix.lower() in _TEXT_SUFFIXES and any(
        part in name for part in _NOTICE_NAME_PARTS
    )


def _is_inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def _listed_documents(root: Path) -> list[tuple[str, Path]]:
    try:
        root_resolved = root.resolve(strict=True)
    except (OSError, RuntimeError):
        return []

    documents: list[tuple[str, Path]] = []
    for directory, child_directories, filenames in os.walk(
        root, followlinks=False
    ):
        current = Path(directory)
        child_directories[:] = [
            name
            for name in child_directories
            if not (current / name).is_symlink()
        ]
        for filename in filenames:
            path = current / filename
            if path.is_symlink() or not path.is_file():
                continue
            relative_path = PurePosixPath(path.relative_to(root).as_posix())
            if not _is_notice_text(relative_path):
                continue
            try:
                resolved = path.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if _is_inside(root_resolved, resolved):
                documents.append((relative_path.as_posix(), path))
    return sorted(documents, key=lambda item: item[0])


def _safe_document(root: Path, document_id: str) -> Path | None:
    if root.is_symlink():
        return None
    try:
        root_resolved = root.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    relative_path = PurePosixPath(document_id)
    if (
        relative_path.is_absolute()
        or "\\" in document_id
        or any(
            ord(character) < 32 or ord(character) == 127
            for character in document_id
        )
        or any(part in {"", ".", ".."} for part in relative_path.parts)
        or relative_path.as_posix() != document_id
        or not _is_notice_text(relative_path)
    ):
        return None

    candidate = root.joinpath(*relative_path.parts)
    current = root
    for part in relative_path.parts:
        current = current / part
        if current.is_symlink():
            return None
    if not candidate.is_file():
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not _is_inside(root_resolved, resolved):
        return None
    return resolved


def create_legal_documents_router(project_root: Path) -> APIRouter:
    """収録済み通知文書を一覧とプレーンテキストで返す router。"""
    router = APIRouter(prefix="/api/legal", tags=["legal"])

    @router.get("/documents", response_model=list[LegalDocumentItem])
    async def list_documents() -> list[LegalDocumentItem]:
        root = _legal_root(project_root)
        if root is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="通知文書を読み込めません。",
            )
        return [
            LegalDocumentItem(id=document_id, name=Path(document_id).name)
            for document_id, _ in _listed_documents(root)
        ]

    @router.get("/document", response_class=FileResponse)
    async def get_document(
        document_id: str = Query(min_length=1, max_length=512),
    ) -> FileResponse:
        root = _legal_root(project_root)
        if root is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="通知文書が見つかりません。",
            )
        listed_ids = {listed_id for listed_id, _ in _listed_documents(root)}
        if document_id not in listed_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="通知文書が見つかりません。",
            )
        path = _safe_document(root, document_id)
        if path is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="通知文書が見つかりません。",
            )
        return FileResponse(
            path,
            media_type="text/plain; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return router


__all__ = ["create_legal_documents_router"]
