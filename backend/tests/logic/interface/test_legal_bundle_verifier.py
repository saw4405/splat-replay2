"""配布用通知文書検査 CLI の振る舞い。"""

from __future__ import annotations

import subprocess
import shutil
import sys
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
VERIFIER = REPOSITORY_ROOT / "scripts" / "verify_legal_bundle.py"


def _make_document_set(root: Path) -> None:
    (root / "third_party" / "example" / "1").mkdir(parents=True)
    (root / "LICENSE").write_text("project terms\n", encoding="utf-8")
    (root / "NOTICE_INDEX.md").write_text(
        "[原文](third_party/example/1/LICENSE.txt)\n", encoding="utf-8"
    )
    (root / "third_party" / "example" / "1" / "LICENSE.txt").write_text(
        "third party terms\n", encoding="utf-8"
    )


def _run(
    source: Path, bundle: Path, project_license: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(VERIFIER),
            "--source",
            str(source),
            "--bundle",
            str(bundle),
            "--project-license",
            str(project_license),
        ],
        check=False,
        capture_output=True,
        text=True,
    )


def test_accepts_exact_bundle_and_resolved_index_links(tmp_path: Path) -> None:
    source = tmp_path / "source"
    bundle = tmp_path / "bundle"
    project_license = tmp_path / "project-license"
    _make_document_set(source)
    _make_document_set(bundle)
    project_license.write_text("project terms\n", encoding="utf-8")

    result = _run(source, bundle, project_license)

    assert result.returncode == 0
    assert "3 件" in result.stdout


def test_accepts_all_currently_collected_documents(tmp_path: Path) -> None:
    source = REPOSITORY_ROOT / "backend" / "packaging" / "legal"
    bundle = tmp_path / "_internal" / "legal"
    bundle.parent.mkdir(parents=True)
    shutil.copytree(source, bundle)

    result = _run(source, bundle, REPOSITORY_ROOT / "LICENSE")

    assert result.returncode == 0
    assert "原文・索引・収録セットを確認しました" in result.stdout


def test_rejects_changed_or_missing_packaged_documents(tmp_path: Path) -> None:
    source = tmp_path / "source"
    bundle = tmp_path / "bundle"
    project_license = tmp_path / "project-license"
    _make_document_set(source)
    _make_document_set(bundle)
    project_license.write_text("project terms\n", encoding="utf-8")
    (bundle / "third_party" / "example" / "1" / "LICENSE.txt").write_text(
        "changed terms\n", encoding="utf-8"
    )

    changed = _run(source, bundle, project_license)
    assert changed.returncode == 1
    assert "原文と一致しません" in changed.stderr

    (bundle / "third_party" / "example" / "1" / "LICENSE.txt").unlink()
    missing = _run(source, bundle, project_license)
    assert missing.returncode == 1
    assert "収録ファイルが一致しません" in missing.stderr


def test_rejects_unreviewed_files_inside_legal_directory(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    bundle = tmp_path / "bundle"
    project_license = tmp_path / "project-license"
    _make_document_set(source)
    _make_document_set(bundle)
    project_license.write_text("project terms\n", encoding="utf-8")
    (source / ".DS_Store").write_bytes(b"unexpected")
    (bundle / ".DS_Store").write_bytes(b"unexpected")

    result = _run(source, bundle, project_license)

    assert result.returncode == 1
    assert "許可していない収録ファイル" in result.stderr


def test_rejects_symlink_inside_bundle(tmp_path: Path) -> None:
    source = tmp_path / "source"
    bundle = tmp_path / "bundle"
    project_license = tmp_path / "project-license"
    _make_document_set(source)
    _make_document_set(bundle)
    project_license.write_text("project terms\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("not packaged", encoding="utf-8")
    linked_file = bundle / "third_party" / "example" / "1" / "LICENSE.txt"
    linked_file.unlink()
    try:
        linked_file.symlink_to(outside)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"この環境ではシンボリックリンクを作成できません: {exc}")

    result = _run(source, bundle, project_license)

    assert result.returncode == 1
    assert "シンボリックリンク" in result.stderr


def test_rejects_index_reference_outside_document_set(tmp_path: Path) -> None:
    source = tmp_path / "source"
    bundle = tmp_path / "bundle"
    project_license = tmp_path / "project-license"
    _make_document_set(source)
    _make_document_set(bundle)
    project_license.write_text("project terms\n", encoding="utf-8")
    (source / "NOTICE_INDEX.md").write_text(
        "[外部](../outside.txt)\n", encoding="utf-8"
    )

    result = _run(source, bundle, project_license)

    assert result.returncode == 1
    assert "文書ディレクトリ外" in result.stderr
