from pathlib import Path

from splat_replay.infrastructure.config import load_settings_from_toml


def test_old_composition_manual_key_does_not_change_edit_mode(
    tmp_path: Path,
) -> None:
    settings_path = tmp_path / "settings.toml"
    original = "[video_edit.composition]\nmanual = true\n"
    settings_path.write_text(original, encoding="utf-8")

    settings = load_settings_from_toml(settings_path)

    assert settings.behavior.manual_editing is False
    assert "manual" not in settings.video_edit.composition.dict()
    assert settings_path.read_text(encoding="utf-8") == original
