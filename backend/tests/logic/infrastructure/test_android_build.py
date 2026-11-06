from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
from types import ModuleType
from collections.abc import Sequence
import zipfile

import pytest


@pytest.fixture
def builder() -> ModuleType:
    path = Path(__file__).resolve().parents[4] / "scripts/build-android.py"
    spec = importlib.util.spec_from_file_location("android_builder", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_explicit_invalid_toolchain_does_not_use_other_installed_sdk(
    builder: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    valid = tmp_path / "valid sdk"
    valid.mkdir()
    monkeypatch.setenv("ANDROID_HOME", str(valid))
    with pytest.raises(builder.BuildError):
        builder.resolve_root(
            tmp_path / "missing sdk", ["ANDROID_HOME"], [valid], "SDK"
        )
    assert builder.resolve_root(None, ["ANDROID_HOME"], [], "SDK") == valid


@pytest.mark.parametrize("failure", ["sign", "certificate", "none"])
def test_build_publishes_only_verified_apk_and_cleans_intermediate_files(
    builder: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    repo = tmp_path / "repo with spaces"
    sdk, jdk = repo / "sdk", repo / "jdk"
    suffix = ".exe" if os.name == "nt" else ""
    for path in [
        sdk / "build-tools/35.0.0" / f"aapt2{suffix}",
        sdk / "build-tools/35.0.0" / f"zipalign{suffix}",
        sdk / "build-tools/35.0.0/lib/d8.jar",
        sdk / "build-tools/35.0.0/lib/apksigner.jar",
        sdk / "platforms/android-35/android.jar",
        *[
            jdk / "bin" / f"{name}{suffix}"
            for name in ["java", "javac", "keytool"]
        ],
        repo / "backend/assets/icon.png",
        repo / "android/res/icon.xml",
        repo / "android/AndroidManifest.xml",
        repo / "android/src/Main.java",
        repo / "android/tests/LanAddressTest.java",
        repo / "android/tests/ConnectionStateTest.java",
        repo / "signing.keystore",
    ]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    output = repo / "dist/android/SplatReplay.apk"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"previous apk")
    monkeypatch.setattr(builder, "REPO", repo)
    options = builder.parser().parse_args(
        [
            "--sdk-root",
            str(sdk),
            "--java-home",
            str(jdk),
            "--keystore",
            str(repo / "signing.keystore"),
        ]
    )
    checks: list[str] = []
    parent_java_home = os.environ.get("JAVA_HOME")

    def fake_run(
        args: Sequence[str | Path],
        env: dict[str, str],
        *,
        capture: bool = False,
    ) -> str:
        argv = [str(a) for a in args]
        assert env["JAVA_HOME"] == str(jdk)
        if argv[1] == "link":
            with zipfile.ZipFile(argv[argv.index("-o") + 1], "w") as apk:
                apk.writestr("AndroidManifest.xml", b"manifest")
        elif "com.android.tools.r8.D8" in argv:
            dex = Path(argv[argv.index("--output") + 1])
            (dex / "classes.dex").write_bytes(b"dex1")
            (dex / "classes2.dex").write_bytes(b"dex2")
        elif Path(argv[0]).name == f"zipalign{suffix}" and argv[1] == "-f":
            shutil.copyfile(argv[-2], argv[-1])
        elif "sign" in argv:
            if failure == "sign":
                raise subprocess.CalledProcessError(1, argv)
            shutil.copyfile(argv[-1], argv[argv.index("--out") + 1])
        elif "-ea" in argv:
            checks.append(argv[-1])
        return ""

    def certificate(
        java: Path, signer: Path, apk: Path, env: dict[str, str]
    ) -> str:
        return (
            "different"
            if failure == "certificate" and apk == output
            else "same"
        )

    monkeypatch.setattr(builder, "run", fake_run)
    monkeypatch.setattr(builder, "signing_certificate", certificate)
    if failure != "none":
        with pytest.raises(
            (builder.BuildError, subprocess.CalledProcessError)
        ):
            builder.build(options)
        assert output.read_bytes() == b"previous apk"
    else:
        assert builder.build(options) == output
        with zipfile.ZipFile(output) as apk:
            assert apk.read("classes.dex") == b"dex1"
            assert apk.read("classes2.dex") == b"dex2"
    assert set(checks) == {"LanAddressTest", "ConnectionStateTest"}
    assert list((repo / ".tmp").iterdir()) == []
    assert os.environ.get("JAVA_HOME") == parent_java_home
