"""Settings Router Contract Tests.

責務：
- Settings エンドポイントの存在を保証する
- レスポンススキーマの検証
- エラーハンドリングの確認

分類: contract
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from fastapi import status
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from splat_replay.application.services import DeviceChecker

if TYPE_CHECKING:
    pass

pytestmark = pytest.mark.contract


def _current_capture_device_name(client: TestClient) -> str:
    response = client.get("/api/settings")
    assert response.status_code == status.HTTP_200_OK
    sections = response.json()["sections"]
    capture_section = next(
        section for section in sections if section["id"] == "capture_device"
    )
    name_field = next(
        field for field in capture_section["fields"] if field["id"] == "name"
    )
    assert isinstance(name_field["value"], str)
    return name_field["value"]


def _route_by_path(router, path: str) -> APIRoute:
    return next(
        route
        for route in router.routes
        if isinstance(route, APIRoute) and route.path == path
    )


class TestSettingsEndpoints:
    """設定エンドポイントのcontractテスト。"""

    def test_get_settings(self, client: TestClient) -> None:
        """GET /api/settings - アプリケーション設定取得。"""
        response = client.get("/api/settings")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        # sectionsフィールドの存在確認
        assert "sections" in data
        assert isinstance(data["sections"], (list, dict))

    def test_get_settings_includes_webview_render_mode(
        self, client: TestClient
    ) -> None:
        """GET /api/settings - webview.render_mode が取得できる。"""
        response = client.get("/api/settings")
        assert response.status_code == status.HTTP_200_OK

        sections = response.json()["sections"]
        assert isinstance(sections, list)

        webview_section = next(
            section for section in sections if section["id"] == "webview"
        )
        render_mode = next(
            field
            for field in webview_section["fields"]
            if field["id"] == "render_mode"
        )

        assert render_mode["type"] == "select"
        assert render_mode["choices"] == ["cpu", "gpu"]
        assert render_mode["choice_labels"] == {
            "cpu": "CPU",
            "gpu": "GPU",
        }
        assert render_mode["value"] in {"cpu", "gpu"}

    def test_get_settings_includes_remote_access_toggle(
        self, client: TestClient
    ) -> None:
        """GET /api/settings - remote_access.enabled が取得できる。"""
        response = client.get("/api/settings")
        assert response.status_code == status.HTTP_200_OK

        sections = response.json()["sections"]
        assert isinstance(sections, list)

        remote_section = next(
            section for section in sections if section["id"] == "remote_access"
        )
        enabled = next(
            field
            for field in remote_section["fields"]
            if field["id"] == "enabled"
        )

        assert enabled["type"] == "boolean"
        assert isinstance(enabled["value"], bool)
        assert enabled["user_editable"] is True

    def test_video_retention_toggles_are_exposed_and_persisted(
        self, client: TestClient
    ) -> None:
        """保持設定はboolean設定として表示され、storage sectionへ保存される。"""
        response = client.get("/api/settings")
        assert response.status_code == status.HTTP_200_OK
        sections = response.json()["sections"]
        storage = next(
            section for section in sections if section["id"] == "storage"
        )
        fields = {field["id"]: field for field in storage["fields"]}

        recorded = fields["keep_recordings_after_edit"]
        edited = fields["keep_edited_after_upload"]
        assert recorded["type"] == "boolean"
        assert edited["type"] == "boolean"
        assert recorded["display_level"] == "basic"
        assert edited["display_level"] == "basic"
        assert recorded["user_editable"] is True
        assert edited["user_editable"] is True
        assert "retained/recorded" in recorded["description"]
        assert "Switch" in recorded["description"]
        assert "retained/edited" in edited["description"]
        assert "保管先:" in recorded["description"]
        assert "保管先:" in edited["description"]

        update = client.put(
            "/api/settings",
            json={
                "sections": [
                    {
                        "id": "storage",
                        "values": {
                            "keep_recordings_after_edit": True,
                            "keep_edited_after_upload": True,
                        },
                    }
                ]
            },
        )
        assert update.status_code == status.HTTP_200_OK

        persisted = client.get("/api/settings")
        assert persisted.status_code == status.HTTP_200_OK
        storage = next(
            section
            for section in persisted.json()["sections"]
            if section["id"] == "storage"
        )
        values = {field["id"]: field["value"] for field in storage["fields"]}
        assert values["keep_recordings_after_edit"] is True
        assert values["keep_edited_after_upload"] is True

    def test_get_settings_exposes_requirement_and_display_level(
        self, client: TestClient
    ) -> None:
        """GET /api/settings - 必須性と表示レベルを別の契約として返す。"""
        response = client.get("/api/settings")
        assert response.status_code == status.HTTP_200_OK

        sections = response.json()["sections"]
        capture_section = next(
            section
            for section in sections
            if section["id"] == "capture_device"
        )
        capture_name = next(
            field
            for field in capture_section["fields"]
            if field["id"] == "name"
        )
        obs_section = next(
            section for section in sections if section["id"] == "obs"
        )
        obs_host = next(
            field
            for field in obs_section["fields"]
            if field["id"] == "websocket_host"
        )

        assert capture_name["requirement"] == "required"
        assert capture_name["display_level"] == "basic"
        assert "recommended" not in capture_name
        assert obs_host["requirement"] == "optional"
        assert obs_host["display_level"] == "advanced"

    def test_get_webview_render_mode(self, client: TestClient) -> None:
        """GET /api/settings/webview-render-mode - 描画モードだけを軽量取得できる。"""
        response = client.get("/api/settings/webview-render-mode")

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"render_mode": "gpu"}

    def test_update_settings_valid(self, client: TestClient) -> None:
        """PUT /api/settings - 設定更新（正常系）。"""
        # 最小限の有効なリクエスト
        request_data = {"sections": []}
        response = client.put("/api/settings", json=request_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "ok"

    def test_update_settings_unknown_section(self, client: TestClient) -> None:
        """PUT /api/settings - 存在しないセクションID（エラー系）。"""
        request_data = {
            "sections": [
                {"id": "unknown_section_id", "values": {"key": "value"}}
            ]
        }
        response = client.put("/api/settings", json=request_data)

        assert response.status_code == status.HTTP_404_NOT_FOUND
        data = response.json()
        assert "detail" in data

    def test_update_settings_unknown_field(self, client: TestClient) -> None:
        """PUT /api/settings - 存在しないフィールド（エラー系）。"""
        # 既知のセクションIDに対して存在しないフィールドを指定
        # セクションIDは実装依存のため、まず設定を取得
        get_response = client.get("/api/settings")
        assert get_response.status_code == status.HTTP_200_OK

        sections_data = get_response.json()["sections"]
        if not sections_data:
            pytest.skip("設定セクションが空のためスキップ")

        # 最初のセクションIDを使用
        if isinstance(sections_data, list):
            first_section_id = sections_data[0].get("id")
        elif isinstance(sections_data, dict):
            first_section_id = list(sections_data.keys())[0]
        else:
            pytest.skip("設定セクション形式が不明")

        request_data = {
            "sections": [
                {
                    "id": first_section_id,
                    "values": {"invalid_field_name": "value"},
                }
            ]
        }
        response = client.put("/api/settings", json=request_data)

        # 無効なフィールドは400または422
        assert response.status_code in [
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ]

    def test_update_settings_invalid_value_type(
        self, client: TestClient
    ) -> None:
        """PUT /api/settings - 無効な値の型（エラー系）。"""
        # バリデーションエラーを引き起こす不正な型
        request_data = {
            "sections": [
                {
                    "id": "obs",
                    "values": {"port": "not_a_number"},
                }  # 数値が期待される場所に文字列
            ]
        }
        response = client.put("/api/settings", json=request_data)

        assert response.status_code in [
            status.HTTP_400_BAD_REQUEST,
            status.HTTP_404_NOT_FOUND,  # obsセクションが存在しない場合
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ]

    def test_update_settings_invalid_schema(self, client: TestClient) -> None:
        """PUT /api/settings - 不正なリクエストスキーマ（エラー系）。"""
        # sectionsフィールドが欠落
        request_data = {"invalid_field": "value"}
        response = client.put("/api/settings", json=request_data)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_update_settings_roundtrip_webview_render_mode(
        self, client: TestClient
    ) -> None:
        """PUT /api/settings - webview.render_mode を更新して再取得できる。"""
        response = client.put(
            "/api/settings",
            json={
                "sections": [
                    {"id": "webview", "values": {"render_mode": "gpu"}}
                ]
            },
        )

        assert response.status_code == status.HTTP_200_OK

        after = client.get("/api/settings")
        assert after.status_code == status.HTTP_200_OK
        sections = after.json()["sections"]
        assert isinstance(sections, list)

        webview_section = next(
            section for section in sections if section["id"] == "webview"
        )
        render_mode = next(
            field
            for field in webview_section["fields"]
            if field["id"] == "render_mode"
        )

        assert render_mode["value"] == "gpu"

    def test_update_settings_roundtrip_remote_access_enabled(
        self, client: TestClient
    ) -> None:
        """PUT /api/settings - remote_access.enabled を更新して再取得できる。"""
        response = client.put(
            "/api/settings",
            json={
                "sections": [
                    {"id": "remote_access", "values": {"enabled": True}}
                ]
            },
        )

        assert response.status_code == status.HTTP_200_OK

        after = client.get("/api/settings")
        assert after.status_code == status.HTTP_200_OK
        sections = after.json()["sections"]
        assert isinstance(sections, list)

        remote_section = next(
            section for section in sections if section["id"] == "remote_access"
        )
        enabled = next(
            field
            for field in remote_section["fields"]
            if field["id"] == "enabled"
        )

        assert enabled["value"] is True


class TestDeviceStatusEndpoints:
    """デバイス状態エンドポイントのcontractテスト。"""

    def test_get_device_status(self, client: TestClient) -> None:
        """GET /api/device/status - デバイス状態取得。"""
        response = client.get("/api/device/status")
        assert response.status_code == status.HTTP_200_OK

        # レスポンス形式の検証
        # is_connected: bool を返すことを想定
        data = response.json()
        assert isinstance(data, (bool, dict))

    def test_update_settings_refreshes_capture_device_name(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PUT /api/settings refreshes the active device name."""
        calls: list[str] = []
        current_name = _current_capture_device_name(client)
        next_name = (
            "MiraBox Capture"
            if current_name != "MiraBox Capture"
            else "Capture Device"
        )

        def _fake_update(self: DeviceChecker, settings: object) -> None:
            calls.append(getattr(settings, "name"))

        monkeypatch.setattr(DeviceChecker, "update_settings", _fake_update)

        response = client.put(
            "/api/settings",
            json={
                "sections": [
                    {
                        "id": "capture_device",
                        "values": {"name": next_name},
                    }
                ]
            },
        )

        assert response.status_code == status.HTTP_200_OK
        assert calls == [next_name]

    def test_update_settings_skips_device_refresh_when_name_is_unchanged(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[str] = []
        current_name = _current_capture_device_name(client)

        def _fake_update(self: DeviceChecker, settings: object) -> None:
            calls.append(getattr(settings, "name"))

        monkeypatch.setattr(DeviceChecker, "update_settings", _fake_update)

        response = client.put(
            "/api/settings",
            json={
                "sections": [
                    {
                        "id": "capture_device",
                        "values": {"name": current_name},
                    }
                ]
            },
        )

        assert response.status_code == status.HTTP_200_OK
        assert calls == []


class TestPermissionDialogEndpoints:
    """許可ダイアログ状態エンドポイントのcontractテスト。"""

    def test_get_camera_permission_dialog_status(
        self, client: TestClient
    ) -> None:
        """GET /api/settings/camera-permission-dialog - カメラ許可ダイアログ状態取得。"""
        response = client.get("/api/settings/camera-permission-dialog")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert "shown" in data
        assert isinstance(data["shown"], bool)

    def test_mark_camera_permission_dialog_shown(
        self, client: TestClient
    ) -> None:
        """POST /api/settings/camera-permission-dialog - カメラ許可ダイアログを表示済みとしてマーク。"""
        request_data = {"shown": True}
        response = client.post(
            "/api/settings/camera-permission-dialog", json=request_data
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "status" in data
        assert data["status"] == "ok"

    def test_get_youtube_permission_dialog_status(
        self, client: TestClient
    ) -> None:
        """GET /api/settings/youtube-permission-dialog - YouTube許可ダイアログ状態取得。"""
        response = client.get("/api/settings/youtube-permission-dialog")
        assert response.status_code == status.HTTP_200_OK

        data = response.json()
        assert "shown" in data
        assert isinstance(data["shown"], bool)

    def test_mark_youtube_permission_dialog_shown(
        self, client: TestClient
    ) -> None:
        """POST /api/settings/youtube-permission-dialog - YouTube許可ダイアログを表示済みとしてマーク。"""
        request_data = {"shown": True}
        response = client.post(
            "/api/settings/youtube-permission-dialog", json=request_data
        )

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert "status" in data
        assert data["status"] == "ok"

    def test_permission_dialog_invalid_request(
        self, client: TestClient
    ) -> None:
        """POST /api/settings/*-permission-dialog - 不正なリクエストスキーマ。"""
        # 不正なフィールド
        request_data = {"invalid_field": True}
        response = client.post(
            "/api/settings/camera-permission-dialog", json=request_data
        )

        # shownフィールドが無い場合はデフォルト値で処理される可能性もあるため、
        # 200または422を許容
        assert response.status_code in [
            status.HTTP_200_OK,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ]


class TestSettingsPersistence:
    """設定の永続化確認テスト。"""

    def test_settings_roundtrip(self, client: TestClient) -> None:
        """設定の取得→更新→再取得のラウンドトリップテスト。"""
        # 1. 現在の設定を取得
        get_response = client.get("/api/settings")
        assert get_response.status_code == status.HTTP_200_OK
        # セクション構造の存在を確認
        assert "sections" in get_response.json()

        # 2. 空の更新を実行（変更なし）
        update_request = {"sections": []}
        update_response = client.put("/api/settings", json=update_request)
        assert update_response.status_code == status.HTTP_200_OK

        # 3. 再度取得して一貫性を確認
        get_response_after = client.get("/api/settings")
        assert get_response_after.status_code == status.HTTP_200_OK

        # 更新していないため、セクション構造は維持される
        assert "sections" in get_response_after.json()


def test_manual_edit_mode_blocks_automatic_processing_and_keeps_preferences(
    client: TestClient,
) -> None:
    from splat_replay.application.services.process.auto_process_service import (
        AutoProcessService,
    )

    assert client.get("/api/process/mode").json() == {
        "manual_editing": False,
        "mode_locked": False,
    }

    with (
        patch.object(
            AutoProcessService, "cancel_pending_process", autospec=True
        ) as cancel_process,
        patch.object(
            AutoProcessService, "cancel_pending_sleep", autospec=True
        ) as cancel_sleep,
    ):
        response = client.put(
            "/api/settings",
            json={
                "sections": [
                    {
                        "id": "behavior",
                        "values": {
                            "manual_editing": True,
                            "edit_after_power_off": False,
                            "sleep_after_upload": True,
                        },
                    }
                ]
            },
        )
    cancel_process.assert_called_once()
    cancel_sleep.assert_called_once()
    assert response.status_code == 200
    assert client.get("/api/process/mode").json() == {
        "manual_editing": True,
        "mode_locked": False,
    }
    for endpoint in (
        "/api/process/start",
        "/api/process/edit-upload",
        "/api/process/edit-upload?auto=true",
        "/api/process/sleep/start",
    ):
        assert client.post(endpoint).status_code == 409

    response = client.put(
        "/api/settings",
        json={
            "sections": [
                {"id": "behavior", "values": {"manual_editing": False}}
            ]
        },
    )
    assert response.status_code == 200
    assert client.get("/api/process/mode").json()["manual_editing"] is False
    behavior = next(
        section
        for section in client.get("/api/settings").json()["sections"]
        if section["id"] == "behavior"
    )
    fields = {field["id"]: field["value"] for field in behavior["fields"]}
    assert fields["edit_after_power_off"] is False
    assert fields["sleep_after_upload"] is True


@pytest.mark.parametrize("busy_operation", ["automatic", "workspace"])
def test_edit_mode_cannot_change_during_processing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, busy_operation: str
) -> None:
    from splat_replay.application.services.editing.editing_projects import (
        EditingProjectsService,
    )
    from splat_replay.application.use_cases.assets.start_edit_upload import (
        StartEditUploadUseCase,
    )

    if busy_operation == "automatic":
        monkeypatch.setattr(
            StartEditUploadUseCase, "is_running", lambda self: True
        )
    else:
        monkeypatch.setattr(
            EditingProjectsService, "workspace_busy", lambda self: True
        )
    locked_mode = {"manual_editing": False, "mode_locked": True}
    assert client.get("/api/process/mode").json() == locked_mode
    request = {
        "sections": [{"id": "behavior", "values": {"manual_editing": True}}]
    }
    assert client.put("/api/settings", json=request).status_code == 409
    assert client.get("/api/process/mode").json() == locked_mode
