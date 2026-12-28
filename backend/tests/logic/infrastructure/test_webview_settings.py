from __future__ import annotations

from pathlib import Path

from splat_replay.infrastructure.adapters.storage.settings_repository import (
    TomlSettingsRepository,
)
from splat_replay.infrastructure.config import load_settings_from_toml


def test_load_settings_defaults_webview_render_mode_to_gpu(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"

    settings = load_settings_from_toml(settings_path, create_if_missing=False)

    assert settings.webview.render_mode == "gpu"


def test_load_settings_defaults_remote_access_to_disabled(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"

    settings = load_settings_from_toml(settings_path, create_if_missing=False)

    assert settings.remote_access.enabled is False


def test_invalid_webview_render_mode_falls_back_to_gpu(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"
    settings_path.write_text(
        '[webview]\nrender_mode = "broken"\n', encoding="utf-8"
    )

    settings = load_settings_from_toml(settings_path, create_if_missing=False)

    assert settings.webview.render_mode == "gpu"


def test_fetch_sections_exposes_labeled_webview_render_mode(
    tmp_path: Path,
) -> None:
    repository = TomlSettingsRepository(
        settings_path=tmp_path / "settings.toml"
    )

    sections = repository.fetch_sections()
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
    assert render_mode["value"] == "gpu"
    assert (
        "プレビュー更新頻度の変更は保存後すぐに反映されます"
        in render_mode["description"]
    )
    assert (
        "描画モードの切り替えは再起動後に反映されます"
        in render_mode["description"]
    )


def test_update_sections_persists_webview_render_mode(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"
    repository = TomlSettingsRepository(settings_path=settings_path)

    repository.update_sections(
        [{"id": "webview", "values": {"render_mode": "gpu"}}]
    )

    settings = load_settings_from_toml(settings_path, create_if_missing=False)

    assert settings.webview.render_mode == "gpu"


def test_fetch_sections_exposes_remote_access_toggle(
    tmp_path: Path,
) -> None:
    repository = TomlSettingsRepository(
        settings_path=tmp_path / "settings.toml"
    )

    sections = repository.fetch_sections()
    remote_section = next(
        section for section in sections if section["id"] == "remote_access"
    )
    enabled = next(
        field for field in remote_section["fields"] if field["id"] == "enabled"
    )

    assert enabled["type"] == "boolean"
    assert enabled["value"] is False
    assert enabled["user_editable"] is True
    assert "LAN" in enabled["description"]


def test_update_sections_persists_remote_access_enabled(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"
    repository = TomlSettingsRepository(settings_path=settings_path)

    repository.update_sections(
        [{"id": "remote_access", "values": {"enabled": True}}]
    )

    settings = load_settings_from_toml(settings_path, create_if_missing=False)

    assert settings.remote_access.enabled is True


def test_match_decoration_is_off_by_default_and_hidden_without_assets(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"

    def shown(available: bool) -> dict[str, object] | None:
        repository = TomlSettingsRepository(
            settings_path=settings_path,
            decoration_available=lambda: available,
        )
        sections = repository.fetch_sections()
        edit = next(s for s in sections if s["id"] == "video_edit")
        return next(
            (
                dict(field)
                for field in edit["fields"]
                if field["id"] == "decorate_matches"
            ),
            None,
        )

    field = shown(True)
    assert field is not None
    assert (field["type"], field["value"], field["display_level"]) == (
        "boolean",
        False,
        "advanced",
    )
    assert shown(False) is None

    TomlSettingsRepository(settings_path=settings_path).update_sections(
        [{"id": "video_edit", "values": {"decorate_matches": True}}]
    )

    saved = shown(True)
    assert saved is not None and saved["value"] is True


def test_fetch_webview_render_mode_avoids_device_enumeration(
    tmp_path: Path,
) -> None:
    class _FailingVideoEnumerator:
        def list_video_devices(self) -> list[str]:
            raise AssertionError("video enumeration should not run")

    class _FailingMicrophoneEnumerator:
        def list_microphones(self) -> list[str]:
            raise AssertionError("microphone enumeration should not run")

        def find_microphone_index(self, device_name: str) -> None:
            raise AssertionError("microphone index search should not run")

    repository = TomlSettingsRepository(
        settings_path=tmp_path / "settings.toml",
        device_enumerator=_FailingVideoEnumerator(),
        microphone_enumerator=_FailingMicrophoneEnumerator(),
    )

    assert repository.fetch_webview_render_mode() == "gpu"
