#!/usr/bin/env python3
"""配布用通知文書の収録物と原文参照を検査する。"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

_MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_TEXT_SUFFIXES = {"", ".apache2", ".md", ".mit", ".rst", ".txt"}
_NOTICE_NAME_PARTS = ("license", "licence", "copying", "notice")


def _is_permitted_document(relative_path: str) -> bool:
    parts = relative_path.split("/")
    if relative_path in {"LICENSE", "NOTICE_INDEX.md"}:
        return True
    if len(parts) < 3 or parts[0] != "third_party":
        return False
    filename = parts[-1]
    suffix = Path(filename).suffix.lower()
    return suffix in _TEXT_SUFFIXES and any(
        part in filename.lower() for part in _NOTICE_NAME_PARTS
    )


def _files_without_symlinks(root: Path) -> dict[str, Path]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"文書ディレクトリがありません: {root}")

    files: dict[str, Path] = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError(
                f"文書セットにシンボリックリンクがあります: {path}"
            )
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"通常ファイルではない項目があります: {path}")
        relative_path = path.relative_to(root).as_posix()
        if not _is_permitted_document(relative_path):
            raise ValueError(
                f"許可していない収録ファイルがあります: {relative_path}"
            )
        files[relative_path] = path
    return files


def _verify_index_links(
    source_root: Path, source_files: dict[str, Path]
) -> None:
    index_path = source_root / "NOTICE_INDEX.md"
    if "NOTICE_INDEX.md" not in source_files:
        raise ValueError("NOTICE_INDEX.md がありません")

    index = index_path.read_text(encoding="utf-8")
    for raw_target in _MARKDOWN_LINK.findall(index):
        target = raw_target.strip().split(maxsplit=1)[0]
        if target.startswith(("https://", "http://", "mailto:", "#")):
            continue
        target = unquote(target.split("#", maxsplit=1)[0])
        if not target:
            continue
        if target.startswith("/") or "\\" in target:
            raise ValueError(
                f"索引に不許可のローカルリンクがあります: {raw_target}"
            )
        resolved = (source_root / target).resolve(strict=False)
        try:
            relative = resolved.relative_to(
                source_root.resolve(strict=True)
            ).as_posix()
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(
                f"索引リンクが文書ディレクトリ外です: {raw_target}"
            ) from exc
        if relative not in source_files:
            raise ValueError(f"索引リンク先の本文がありません: {raw_target}")


def verify_legal_bundle(
    source_root: Path, bundle_root: Path, project_license: Path
) -> int:
    """収録ファイルが原文セットと一致し、索引参照が解決することを検査する。"""
    source_files = _files_without_symlinks(source_root)
    bundle_files = _files_without_symlinks(bundle_root)
    _verify_index_links(source_root, source_files)

    if "LICENSE" not in source_files:
        raise ValueError("独自 LICENSE が文書セットにありません")
    if source_files["LICENSE"].read_bytes() != project_license.read_bytes():
        raise ValueError(
            "収録対象 LICENSE とプロジェクト LICENSE が一致しません"
        )

    missing = sorted(source_files.keys() - bundle_files.keys())
    extra = sorted(bundle_files.keys() - source_files.keys())
    if missing or extra:
        raise ValueError(
            f"収録ファイルが一致しません (不足={missing}, 余分={extra})"
        )

    for relative_path, source_path in source_files.items():
        source_bytes = source_path.read_bytes()
        source_bytes.decode("utf-8")
        if source_bytes != bundle_files[relative_path].read_bytes():
            raise ValueError(f"収録本文が原文と一致しません: {relative_path}")
    return len(source_files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--project-license", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        count = verify_legal_bundle(
            arguments.source, arguments.bundle, arguments.project_license
        )
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"通知文書の収録検査に失敗しました: {exc}", file=sys.stderr)
        return 1
    print(f"通知文書 {count} 件の原文・索引・収録セットを確認しました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
