"""Settings repository adapter backed by AppSettings TOML."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, cast

from pydantic import BaseModel, SecretStr
from splat_replay.application.interfaces import (
    SectionUpdate,
    SettingDisplayLevel,
    SettingFieldData,
    SettingRequirement,
    SettingSectionData,
    SettingsRepositoryPort,
)
from splat_replay.application.services.common.settings_service import (
    SettingsServiceError,
    UnknownSettingsFieldError,
    UnknownSettingsSectionError,
)
from splat_replay.domain.config import SECTION_CLASSES
from splat_replay.domain.config.video_edit import ThumbnailDesign
from splat_replay.application.interfaces.thumbnail_design import (
    ThumbnailAssetsPort,
)
from splat_replay.infrastructure.adapters.image.thumbnail_assets import (
    ThumbnailAssets,
)
from splat_replay.infrastructure.config import (
    _ui_type_of,
    get_setting_structure,
    load_settings_from_toml,
    save_settings_to_toml,
)
from splat_replay.infrastructure.filesystem import paths

if TYPE_CHECKING:
    from splat_replay.application.interfaces import (
        CaptureDeviceEnumeratorPort,
        MicrophoneEnumeratorPort,
    )


class TomlSettingsRepository(SettingsRepositoryPort):
    """Persist and load settings metadata via AppSettings."""

    def __init__(
        self,
        settings_path: Path | None = None,
        device_enumerator: CaptureDeviceEnumeratorPort | None = None,
        microphone_enumerator: MicrophoneEnumeratorPort | None = None,
        thumbnail_assets: ThumbnailAssetsPort | None = None,
        decoration_available: Callable[[], bool] = lambda: False,
    ) -> None:
        self._decoration_available = decoration_available
        self._settings_path = settings_path or paths.SETTINGS_FILE
        self._thumbnail_assets = thumbnail_assets or ThumbnailAssets(
            settings_path=self._settings_path
        )
        self._device_enumerator = device_enumerator
        self._microphone_enumerator = microphone_enumerator

    def invalidate_device_caches(self) -> None:
        """デバイス列挙のキャッシュを無効化する。"""
        if self._device_enumerator is not None and hasattr(
            self._device_enumerator, "invalidate_cache"
        ):
            self._device_enumerator.invalidate_cache()  # type: ignore[attr-defined]
        if self._microphone_enumerator is not None and hasattr(
            self._microphone_enumerator, "invalidate_cache"
        ):
            self._microphone_enumerator.invalidate_cache()  # type: ignore[attr-defined]

    def fetch_sections(self) -> List[SettingSectionData]:
        settings = load_settings_from_toml(self._settings_path)
        structure = get_setting_structure()

        sections: List[SettingSectionData] = []
        for section_id, section_meta in structure.items():
            # get_setting_structure() returns dynamic metadata; cast for access.
            section_meta_dict = cast(Dict[str, Any], section_meta)
            section_label = str(section_meta_dict["display"])
            section_model = getattr(settings, section_id)
            if not isinstance(section_model, BaseModel):
                raise SettingsServiceError(
                    f"Settings section '{section_id}' is not a Pydantic model"
                )

            fields = self._build_fields(
                type(section_model), section_model, section_id
            )
            sections.append(
                SettingSectionData(
                    id=section_id,
                    label=section_label,
                    fields=fields,
                )
            )
        return sections

    def fetch_webview_render_mode(self) -> str:
        settings = load_settings_from_toml(self._settings_path)
        return settings.webview.render_mode

    def fetch_remote_access_enabled(self) -> bool:
        settings = load_settings_from_toml(self._settings_path)
        return settings.remote_access.enabled

    def update_sections(self, updates: List[SectionUpdate]) -> None:
        with self._thumbnail_assets.guard():
            self._update_sections(updates)

    def _update_sections(self, updates: List[SectionUpdate]) -> None:
        if not updates:
            return

        settings = load_settings_from_toml(self._settings_path)

        for section in updates:
            section_id = section["id"]
            section_cls = SECTION_CLASSES.get(section_id)
            if section_cls is None:
                raise UnknownSettingsSectionError(section_id)

            current_section = getattr(settings, section_id)
            if not isinstance(current_section, BaseModel):
                raise SettingsServiceError(
                    f"Settings section '{section_id}' is not a Pydantic model"
                )

            merged = self._merge_section_values(
                current_section, section["values"], section_id
            )
            setattr(settings, section_id, section_cls(**merged))

        design = (
            settings.video_edit.thumbnail_design
            or self._thumbnail_assets.default_design()
        )
        self._thumbnail_assets.validate_references(design)
        settings.video_edit.thumbnail_design = design
        save_settings_to_toml(settings, self._settings_path)

    def _build_fields(
        self,
        model_cls: type[BaseModel],
        model_value: BaseModel,
        section_id: str = "",
        parent_field_id: str = "",
    ) -> List[SettingFieldData]:
        fields: List[SettingFieldData] = []

        for field_name, model_field in model_cls.__fields__.items():
            if section_id == "video_edit" and field_name == "composition":
                continue  # 専用ダイアログで設定する。
            if (
                section_id == "video_edit"
                and field_name == "decorate_matches"
                and not self._decoration_available()
            ):
                continue  # 素材が無い環境では選べない。
            if section_id == "video_edit" and field_name == "thumbnail_design":
                design = (
                    getattr(model_value, field_name)
                    or self._thumbnail_assets.default_design()
                )
                fields.append(
                    {
                        "id": field_name,
                        "label": "サムネイルデザイン",
                        "description": "専用ダイアログで編集します",
                        "type": "thumbnail_design",
                        "requirement": "optional",
                        "display_level": "advanced",
                        "user_editable": True,
                        "value": design.dict(),
                    }
                )
                continue
            label = model_field.field_info.title or field_name
            description = model_field.field_info.description or ""
            if section_id == "storage":
                retained_path_field = {
                    "keep_recordings_after_edit": "retained_recorded_dir",
                    "keep_edited_after_upload": "retained_edited_dir",
                }.get(field_name)
                retained_path = (
                    getattr(model_value, retained_path_field, None)
                    if retained_path_field is not None
                    else None
                )
                if isinstance(retained_path, Path):
                    description = (
                        f"{description} 保管先: {retained_path}"
                    ).strip()
            requirement = cast(
                SettingRequirement,
                model_field.field_info.extra.get("requirement", "optional"),
            )
            display_level = cast(
                SettingDisplayLevel,
                model_field.field_info.extra.get("display_level", "advanced"),
            )
            requirement_note = model_field.field_info.extra.get(
                "requirement_note"
            )
            user_editable = bool(
                model_field.field_info.extra.get("user_editable", False)
            )

            field_type, choices = _ui_type_of(model_field)

            attribute_value = getattr(model_value, field_name)

            if isinstance(attribute_value, BaseModel):
                child_fields = self._build_fields(
                    type(attribute_value),
                    attribute_value,
                    section_id,
                    field_name,
                )
                group_editable = user_editable or any(
                    child.get("user_editable", False) for child in child_fields
                )
                field_data: SettingFieldData = {
                    "id": field_name,
                    "label": label,
                    "description": description,
                    "type": "group",
                    "requirement": requirement,
                    "display_level": display_level,
                    "user_editable": group_editable,
                    "children": child_fields,
                    "value": self._group_value_from_children(child_fields),
                }
                if isinstance(requirement_note, str):
                    field_data["requirement_note"] = requirement_note
                fields.append(field_data)
                continue

            serialized_value = self._serialize_value(attribute_value)
            field_data = SettingFieldData(
                id=field_name,
                label=label,
                description=description,
                type=field_type,
                requirement=requirement,
                display_level=display_level,
                user_editable=user_editable,
            )
            if isinstance(requirement_note, str):
                field_data["requirement_note"] = requirement_note

            # キャプチャデバイスの場合は動的に選択肢を追加
            should_add_device_choices = (
                # record.capture_device フィールド
                (section_id == "record" and field_name == "capture_device")
                # capture_device.name フィールド
                or (section_id == "capture_device" and field_name == "name")
                # record グループ内の capture_device.name フィールド
                or (
                    section_id == "record"
                    and parent_field_id == "capture_device"
                    and field_name == "name"
                )
            )

            if (
                should_add_device_choices
                and self._device_enumerator is not None
            ):
                try:
                    devices = self._device_enumerator.list_video_devices()
                    if devices:
                        field_data["type"] = "select"
                        field_data["choices"] = devices
                        # 現在の値がリストにない場合は追加
                        if (
                            isinstance(serialized_value, str)
                            and serialized_value
                            and serialized_value not in devices
                        ):
                            field_data["choices"].append(serialized_value)
                except Exception:
                    # デバイス列挙に失敗した場合はテキスト入力にフォールバック
                    pass

            should_add_microphone_choices = (
                section_id == "speech_transcriber"
                and field_name == "mic_device_name"
            )
            if (
                should_add_microphone_choices
                and self._microphone_enumerator is not None
            ):
                try:
                    devices = self._microphone_enumerator.list_microphones()
                    if devices:
                        field_data["type"] = "select"
                        field_data["choices"] = devices
                        if (
                            isinstance(serialized_value, str)
                            and serialized_value
                            and serialized_value not in devices
                        ):
                            field_data["choices"].append(serialized_value)
                except Exception:
                    pass

            if choices:
                field_data["choices"] = list(choices)
            choice_labels = model_field.field_info.extra.get("choice_labels")
            if isinstance(choice_labels, Mapping):
                field_data["choice_labels"] = {
                    str(key): str(value)
                    for key, value in choice_labels.items()
                }

            field_data["value"] = serialized_value
            fields.append(field_data)

        return fields

    def _group_value_from_children(
        self, children: List[SettingFieldData]
    ) -> Dict[str, Any]:
        group_value: Dict[str, Any] = {}
        for child in children:
            child_id = child["id"]
            if child["type"] == "group":
                nested_children = child.get("children", [])
                group_value[child_id] = self._group_value_from_children(
                    nested_children
                )
            else:
                value = child.get("value")
                if isinstance(value, dict):
                    group_value[child_id] = value
                elif value is None:
                    group_value[child_id] = ""
                else:
                    group_value[child_id] = value
        return group_value

    def _serialize_value(self, value: object) -> Any:
        """Convert a Pydantic model field value to JSON-serializable format."""
        if isinstance(value, SecretStr):
            return value.get_secret_value()
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, list):
            return [self._serialize_list_item(item) for item in value]
        if isinstance(value, (str, int, float, bool)):
            return value
        return None

    def _serialize_list_item(self, item: object) -> str:
        if isinstance(item, SecretStr):
            return item.get_secret_value()
        return str(item)

    def _merge_section_values(
        self,
        current: BaseModel,
        updates: Mapping[str, Any],
        section_path: str,
    ) -> Dict[str, object]:
        merged: Dict[str, object] = current.dict()
        for field_id, new_value in updates.items():
            if not hasattr(current, field_id):
                raise UnknownSettingsFieldError(section_path, field_id)

            existing_value = getattr(current, field_id)
            if isinstance(existing_value, ThumbnailDesign):
                merged[field_id] = ThumbnailDesign.parse_obj(new_value).dict()
            elif isinstance(existing_value, BaseModel):
                if not isinstance(new_value, dict):
                    raise UnknownSettingsFieldError(section_path, field_id)
                nested_updates: Mapping[str, Any] = new_value
                merged[field_id] = self._merge_section_values(
                    existing_value,
                    nested_updates,
                    f"{section_path}.{field_id}",
                )
            else:
                merged[field_id] = new_value

        return merged
