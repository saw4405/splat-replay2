"""収録済み通知文書 API の外部契約。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from splat_replay.interface.web.routers.legal_documents import (
    create_legal_documents_router,
)

pytestmark = pytest.mark.contract


def _client(project_root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(create_legal_documents_router(project_root))
    return TestClient(app)


def _write_document(project_root: Path, relative_path: str, body: str) -> Path:
    path = project_root / "backend" / "packaging" / "legal" / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def test_lists_and_serves_only_allowlisted_notice_text(tmp_path: Path) -> None:
    """一覧 ID だけを no-store のプレーンテキストとして取得できる。"""
    _write_document(tmp_path, "LICENSE", "独自条件\n")
    _write_document(tmp_path, "NOTICE_INDEX.md", "索引\n")
    _write_document(
        tmp_path, "third_party/example/1/LICENSE.md", "Third party\n"
    )
    _write_document(
        tmp_path, "third_party/example/1/README.md", "Not a notice\n"
    )
    client = _client(tmp_path)

    listed = client.get("/api/legal/documents")
    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()} == {
        "LICENSE",
        "NOTICE_INDEX.md",
        "third_party/example/1/LICENSE.md",
    }

    response = client.get(
        "/api/legal/document",
        params={"document_id": "third_party/example/1/LICENSE.md"},
    )
    assert response.status_code == 200
    assert response.text == "Third party\n"
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_every_collected_source_text_is_available_in_the_viewer(
    tmp_path: Path,
) -> None:
    """現在の収集済み文書すべてを一覧から選べる。"""
    repository_root = Path(__file__).resolve().parents[3]
    source = repository_root / "backend" / "packaging" / "legal"
    copied_source = tmp_path / "backend" / "packaging" / "legal"
    copied_source.parent.mkdir(parents=True)
    shutil.copytree(source, copied_source)
    expected_ids = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*")
        if path.is_file()
    }

    response = _client(tmp_path).get("/api/legal/documents")

    assert response.status_code == 200
    assert {item["id"] for item in response.json()} == expected_ids
    assert {
        "third_party/sniffio/1.3.1/LICENSE.MIT",
        "third_party/sniffio/1.3.1/LICENSE.APACHE2",
    } <= expected_ids
    for document_id in (
        "third_party/sniffio/1.3.1/LICENSE.MIT",
        "third_party/sniffio/1.3.1/LICENSE.APACHE2",
    ):
        assert (
            _client(tmp_path)
            .get("/api/legal/document", params={"document_id": document_id})
            .status_code
            == 200
        )


@pytest.mark.parametrize(
    "document_id",
    [
        "../outside/LICENSE",
        "third_party/../LICENSE",
        "third_party/example/1/README.md",
    ],
)
def test_rejects_unlisted_or_escaping_document_id(
    tmp_path: Path, document_id: str
) -> None:
    """任意パスや一覧にない本文を読ませない。"""
    _write_document(tmp_path, "LICENSE", "独自条件\n")
    _write_document(tmp_path, "NOTICE_INDEX.md", "索引\n")
    _write_document(tmp_path, "third_party/example/1/README.md", "not allowed")

    response = _client(tmp_path).get(
        "/api/legal/document", params={"document_id": document_id}
    )

    assert response.status_code == 404


def test_rechecks_symlink_after_document_was_listed(tmp_path: Path) -> None:
    """一覧取得後に本文が外部リンクへ置換された場合も拒否する。"""
    _write_document(tmp_path, "LICENSE", "独自条件\n")
    _write_document(tmp_path, "NOTICE_INDEX.md", "索引\n")
    notice = _write_document(
        tmp_path, "third_party/example/1/LICENSE", "original body"
    )
    outside = tmp_path / "outside.txt"
    outside.write_text("outside body", encoding="utf-8")
    client = _client(tmp_path)

    listed = client.get("/api/legal/documents")
    assert listed.status_code == 200
    assert any(
        item["id"] == "third_party/example/1/LICENSE" for item in listed.json()
    )

    try:
        notice.unlink()
        notice.symlink_to(outside)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"この環境ではシンボリックリンクを作成できません: {exc}")

    response = client.get(
        "/api/legal/document",
        params={"document_id": "third_party/example/1/LICENSE"},
    )
    assert response.status_code == 404
