#!/usr/bin/env python3
"""ローカルのSDK/JDKでAndroid APKを作る。SpectreやGradleは使用しない。"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
import zipfile

REPO = Path(__file__).resolve().parents[1]


class BuildError(RuntimeError):
    """ビルド前提または成果物の検証失敗。"""


def resolve_root(
    explicit: Path | None,
    variables: Sequence[str],
    candidates: Sequence[Path],
    label: str,
) -> Path:
    """明示されたパスが不正なら、別の環境へ黙って切り替えない。"""
    if explicit is not None:
        selected = explicit.expanduser()
    else:
        configured = next(
            (os.environ[name] for name in variables if os.environ.get(name)), None
        )
        selected = (
            Path(configured).expanduser()
            if configured
            else next((p for p in candidates if p.is_dir()), None)
        )
    if selected is None or not selected.is_dir():
        raise BuildError(
            f"{label}が見つかりません。docs/resident-desktop.md のAndroidビルド手順を確認してください。"
        )
    return selected.resolve()


def required(path: Path) -> Path:
    if not path.is_file():
        raise BuildError(f"必要なツールがありません: {path}")
    return path


def run(
    args: Sequence[str | Path], env: dict[str, str], *, capture: bool = False
) -> str:
    result = subprocess.run(
        [str(arg) for arg in args],
        check=True,
        env=env,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout or ""


def signing_certificate(
    java: Path, signer: Path, apk: Path, env: dict[str, str]
) -> str:
    output = run(
        [java, "-jar", signer, "verify", "--print-certs", apk], env, capture=True
    )
    certificates = re.findall(
        r"^Signer #\d+ certificate SHA-256 digest: (\w+)$", output, flags=re.MULTILINE
    )
    if len(certificates) != 1:
        raise BuildError(f"APKの署名証明書を一意に確認できません: {apk}")
    return certificates[0].lower()


def publish_apk(signed: Path, output: Path) -> None:
    """署名検証に成功したAPKだけを、出力先と同じファイルシステムで置換する。"""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=output.parent, prefix=".SplatReplay-", suffix=".apk", delete=False
    ) as f:
        pending = Path(f.name)
    try:
        shutil.copyfile(signed, pending)
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)


def build(options: argparse.Namespace) -> Path:
    local = REPO / ".task/android"
    sdk_candidates = [
        local / "sdk",
        Path.home() / "Library/Android/sdk",
        Path.home() / "Android/Sdk",
    ]
    if os.environ.get("LOCALAPPDATA"):
        sdk_candidates.append(Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk")
    sdk = resolve_root(
        options.sdk_root,
        ["ANDROID_HOME", "ANDROID_SDK_ROOT"],
        sdk_candidates,
        "Android SDK",
    )
    jdk = resolve_root(
        options.java_home,
        ["JAVA_HOME"],
        [local / "jdk17/Contents/Home", local / "jdk17"],
        "JDK",
    )
    suffix = ".exe" if os.name == "nt" else ""
    java = required(jdk / "bin" / f"java{suffix}")
    javac = required(jdk / "bin" / f"javac{suffix}")
    keytool = required(jdk / "bin" / f"keytool{suffix}")
    tools = sdk / "build-tools" / options.build_tools_version
    aapt = required(tools / f"aapt2{suffix}")
    align = required(tools / f"zipalign{suffix}")
    dex_compiler = required(tools / "lib/d8.jar")
    signer = required(tools / "lib/apksigner.jar")
    android_jar = required(sdk / f"platforms/android-{options.platform}/android.jar")
    env = dict(os.environ, JAVA_HOME=str(jdk))
    env["PATH"] = str(jdk / "bin") + os.pathsep + env.get("PATH", "")
    # 既存の鍵を優先し、SDKやJDKの導入と署名鍵の移行を混同しない。
    key = options.keystore
    if key is None:
        key = next(
            (
                p
                for p in [
                    local / "debug.keystore",
                    Path.home() / ".android/debug.keystore",
                ]
                if p.is_file()
            ),
            local / "debug.keystore",
        )
    key = key.expanduser().resolve()
    output = options.output.expanduser().resolve()
    reference = options.reference_apk
    if reference is None and output.is_file():
        reference = output
    if reference is not None:
        reference = required(reference.expanduser().resolve())
    print(
        f"SDK: {sdk}\nJDK: {jdk}\nBuild Tools: {options.build_tools_version}",
        flush=True,
    )
    temp_root = REPO / ".tmp"
    temp_root.mkdir(exist_ok=True)
    # 中間生成物は成功・失敗のどちらでもこのコンテキストの終了時に削除する。
    with tempfile.TemporaryDirectory(
        prefix="android-build-", dir=temp_root
    ) as temporary:
        work = Path(temporary)
        resources = work / "res"
        shutil.copytree(REPO / "android/res", resources)
        (resources / "drawable").mkdir(exist_ok=True)
        shutil.copy2(REPO / "backend/assets/icon.png", resources / "drawable/icon.png")
        classes, tests, dex = [work / name for name in ["classes", "tests", "dex"]]
        for directory in [classes, tests, dex]:
            directory.mkdir()
        unsigned, aligned, signed = [
            work / f"{name}.apk" for name in ["unsigned", "aligned", "signed"]
        ]
        run([aapt, "compile", "--dir", resources, "-o", work / "resources.zip"], env)
        run(
            [
                aapt,
                "link",
                "-o",
                unsigned,
                "-I",
                android_jar,
                "--manifest",
                REPO / "android/AndroidManifest.xml",
                "--min-sdk-version",
                "26",
                "--target-sdk-version",
                str(options.platform),
                "--version-code",
                str(options.version_code),
                "--version-name",
                options.version_name,
                work / "resources.zip",
            ],
            env,
        )
        sources = sorted((REPO / "android/src").rglob("*.java"))
        run(
            [
                javac,
                "-encoding",
                "UTF-8",
                "--release",
                "8",
                "-classpath",
                android_jar,
                "-d",
                classes,
                *sources,
            ],
            env,
        )
        checks = sorted((REPO / "android/tests").glob("*Test.java"))
        if not checks:
            raise BuildError("Androidの回帰テストが見つかりません。")
        run(
            [
                javac,
                "-encoding",
                "UTF-8",
                "--release",
                "8",
                "-classpath",
                classes,
                "-d",
                tests,
                *checks,
            ],
            env,
        )
        for check in checks:
            run(
                [
                    java,
                    "-ea",
                    "-cp",
                    os.pathsep.join([str(classes), str(tests)]),
                    check.stem,
                ],
                env,
            )
        run(
            [
                java,
                "-cp",
                dex_compiler,
                "com.android.tools.r8.D8",
                "--min-api",
                "26",
                "--lib",
                android_jar,
                "--output",
                dex,
                *sorted(classes.rglob("*.class")),
            ],
            env,
        )
        dex_files = sorted(dex.glob("classes*.dex"))
        if not dex_files:
            raise BuildError("DEXファイルが生成されませんでした。")
        with zipfile.ZipFile(unsigned, "a") as apk:
            for path in dex_files:
                apk.write(path, path.name)
        run([align, "-f", "4", unsigned, aligned], env)
        if not key.exists():
            if options.keystore is not None or reference is not None:
                raise BuildError(
                    "指定の署名鍵がありません。既存APKの更新用の鍵を指定してください。"
                )
            key.parent.mkdir(parents=True, exist_ok=True)
            run(
                [
                    keytool,
                    "-genkeypair",
                    "-keystore",
                    key,
                    "-storepass",
                    "android",
                    "-keypass",
                    "android",
                    "-alias",
                    "androiddebugkey",
                    "-keyalg",
                    "RSA",
                    "-keysize",
                    "2048",
                    "-validity",
                    "10000",
                    "-dname",
                    "CN=Android Debug,O=Android,C=US",
                ],
                env,
            )
        run(
            [
                java,
                "-jar",
                signer,
                "sign",
                "--ks",
                key,
                "--ks-pass",
                "pass:android",
                "--key-pass",
                "pass:android",
                "--out",
                signed,
                aligned,
            ],
            env,
        )
        run([java, "-jar", signer, "verify", "--verbose", signed], env)
        run([align, "-c", "4", signed], env)
        if reference is not None and signing_certificate(
            java, signer, signed, env
        ) != signing_certificate(java, signer, reference, env):
            raise BuildError(
                "既存APKと署名鍵が異なります。元の鍵を指定してください。既存APKは変更していません。"
            )
        publish_apk(signed, output)
    print(f"APK: {output}\nSHA-256: {hashlib.sha256(output.read_bytes()).hexdigest()}")
    return output


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--sdk-root", type=Path)
    result.add_argument("--java-home", type=Path)
    result.add_argument("--build-tools-version", default="35.0.0")
    result.add_argument("--platform", type=int, default=35)
    # 現在のローカル配布物1.6と一致させる。将来の更新時は明示指定できる。
    result.add_argument("--version-code", type=int, default=7)
    result.add_argument("--version-name", default="1.6")
    result.add_argument("--keystore", type=Path)
    result.add_argument(
        "--reference-apk", type=Path, help="上書き更新の署名互換性を検証する既存APK"
    )
    result.add_argument(
        "--output", type=Path, default=REPO / "dist/android/SplatReplay.apk"
    )
    return result


def main() -> int:
    try:
        build(parser().parse_args())
    except (BuildError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Androidビルド失敗: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
