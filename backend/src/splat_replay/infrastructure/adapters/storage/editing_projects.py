"""編集プロジェクトと素材を更新から独立した領域に保存する。"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, BinaryIO

from splat_replay.infrastructure.adapters.video.bounded_subprocess import (
    run_bounded_subprocess,
)

IS_WINDOWS = sys.platform == "win32"


class FileEditingProjectRepository:
    def __init__(self, root: Path) -> None:
        self.root = root
        for name in ("projects", "assets", "outputs"):
            (root / name).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _id(value: str) -> str:
        if not re.fullmatch(r"[a-f0-9]{32}", value):
            raise FileNotFoundError("対象が見つかりません")
        return value

    def _project_id(self, value: str) -> str:
        return value if value == "workspace" else self._id(value)

    def _read(self, path: Path) -> dict[str, Any]:
        if path.is_symlink() or not path.resolve().is_relative_to(
            self.root.resolve()
        ):
            raise ValueError("保存ファイルの場所が不正です")
        with path.open(encoding="utf-8") as stream:
            value = json.load(stream)
        if not isinstance(value, dict) or value.get("version") != 1:
            raise ValueError("未対応の保存形式です")
        return value

    def _write(self, path: Path, value: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        name = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as stream:
                name = stream.name
                json.dump(value, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if name and os.path.exists(name):
                os.unlink(name)

    def list_projects(self) -> list[dict[str, Any]]:
        return [
            self._read(path)
            for path in sorted((self.root / "projects").glob("*.json"))
        ]

    def get_project(self, project_id: str) -> dict[str, Any]:
        return self._read(
            self.root / "projects" / f"{self._project_id(project_id)}.json"
        )

    def save_project(self, project: dict[str, Any]) -> None:
        self._write(
            self.root / "projects" / f"{self._project_id(project['id'])}.json",
            project,
        )

    def delete_project(self, project_id: str) -> None:
        directory = self.root / "projects"
        path = directory / f"{self._project_id(project_id)}.json"
        if (
            directory.is_symlink()
            or path.is_symlink()
            or not path.resolve().is_relative_to(directory.resolve())
        ):
            raise ValueError("プロジェクトの保存先が不正です")
        path.unlink()

    def list_assets(self) -> list[dict[str, Any]]:
        return [
            self._read(path)
            for path in sorted((self.root / "assets").glob("*.json"))
        ]

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        return self._read(self.root / "assets" / f"{self._id(asset_id)}.json")

    def asset_path(self, asset_id: str) -> Path:
        asset = self.get_asset(asset_id)
        suffix = asset["suffix"]
        if not isinstance(suffix, str) or not re.fullmatch(
            r"\.[a-z0-9]{1,8}", suffix
        ):
            raise ValueError("素材の保存形式が不正です")
        path = self.root / "assets" / f"{self._id(asset_id)}{suffix}"
        if path.is_symlink() or not path.resolve().is_relative_to(
            (self.root / "assets").resolve()
        ):
            raise ValueError("素材の保存先が不正です")
        return path

    def save_asset(self, asset: dict[str, Any], source: BinaryIO) -> Path:
        asset_id = self._id(asset["id"])
        suffix = asset["suffix"]
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
            raise ValueError("素材の拡張子が不正です")
        path = self.root / "assets" / f"{asset_id}{suffix}"
        try:
            with path.open("xb") as target:
                shutil.copyfileobj(source, target)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path

    async def probe_asset(self, path: Path, kind: str) -> float:
        if kind == "image":
            from PIL import Image, UnidentifiedImageError

            try:
                with Image.open(path) as image:
                    allowed = {
                        ".png": "PNG",
                        ".jpg": "JPEG",
                        ".jpeg": "JPEG",
                        ".webp": "WEBP",
                    }
                    if image.format != allowed.get(path.suffix.lower()):
                        raise ValueError("画像の形式が拡張子と一致しません")
                    image.verify()
            except (UnidentifiedImageError, OSError) as exc:
                raise ValueError("画像を読み取れません") from exc
            return 0.0
        command = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type:stream_disposition=attached_pic",
            "-of",
            "json",
            str(path),
        ]
        try:
            if IS_WINDOWS:
                result = await run_bounded_subprocess(
                    command, timeout=15, max_output=1024 * 1024
                )
                stdout, returncode = result.stdout, result.returncode
            else:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    stdout, _ = await asyncio.wait_for(
                        process.communicate(), timeout=15
                    )
                except BaseException:
                    if process.returncode is None:
                        process.kill()
                    await process.wait()
                    raise
                returncode = process.returncode
        except FileNotFoundError as exc:
            raise RuntimeError("FFprobe が見つかりません") from exc
        try:
            data = json.loads(stdout)
            duration = float(data["format"]["duration"])
            streams = data["streams"]
            expected = "video" if kind == "video" else "audio"
            valid_stream = any(
                stream.get("codec_type") == expected
                and not (
                    expected == "video"
                    and stream.get("disposition", {}).get("attached_pic")
                )
                for stream in streams
            )
            if (
                returncode != 0
                or not valid_stream
                or not math.isfinite(duration)
                or duration <= 0
            ):
                raise ValueError("素材の形式または長さを確認できません")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("素材の形式または長さを確認できません") from exc
        return duration

    def update_asset(self, asset: dict[str, Any]) -> None:
        self._write(
            self.root / "assets" / f"{self._id(asset['id'])}.json", asset
        )

    def delete_asset(self, asset_id: str) -> None:
        asset_id = self._id(asset_id)
        for path in (self.root / "assets").glob(f"{asset_id}.*"):
            path.unlink(missing_ok=True)

    def output_path(self, project_id: str, output_id: str) -> Path:
        path = (
            self.root
            / "outputs"
            / f"{self._project_id(project_id)}-{self._id(output_id)}.mp4"
        )
        if path.is_symlink() or not path.resolve().is_relative_to(
            (self.root / "outputs").resolve()
        ):
            raise ValueError("出力先が不正です")
        return path
