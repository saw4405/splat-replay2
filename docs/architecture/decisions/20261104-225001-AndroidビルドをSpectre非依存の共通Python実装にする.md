# Android ビルドを Spectre 非依存の共通 Python 実装にする

- ID: 20261104-225001
- 状態: accepted
- 日時: 2026-11-04T22:50:01+09:00
- 判断者: 共同

## 目的・問題

ユーザーの依頼は、Spectre に依存せず Android アプリをビルドできるようにすること。既存の Android アプリとツールチェーンを保ち、Mac からもローカルの SDK / JDK で APK を作れる共通のビルド入口を定める。

## 前提・制約

- 既存の Android ビルドは Windows 用 PowerShell に処理が集まっていた。`docs/resident-desktop.md` は SDK Platform 35、Build Tools 35.0.0、JDK 17 を使い、Gradle と追加 Android ライブラリを導入しない方式を記載している。
- 既存 APK の binary manifest を確認した結果として、メインエージェントは `versionCode=7` / `versionName=1.6` を報告した。従来の PowerShell 既定値 `6` / `1.5` は古かったため、共通実装の既定値を合わせた。
- ローカル JDK 17 は配置済みだが SDK は未導入である。SDK ライセンス同意はユーザーの回答待ちであり、本 ADR で同意したことにはしない。
- Mac の `~/.android/debug.keystore` は既存 APK と公開証明書が一致しないと確認された。既存鍵を一度だけ Mac へ移すか、Mac の鍵へ切り替えるかは未決である。
- 実装テスト 4 件、Mac JDK による Java テスト 2 件、Ruff / ty が成功したとメインエージェントから報告された。APK の実ビルドと Windows PowerShell 互換性は未確認である。

## 判断

1. ビルド処理の唯一の実装を Python 標準ライブラリだけで構成する `scripts/build-android.py` に置く。既存の `scripts/build-android.ps1` は引数と終了コードを引き継ぐ薄い互換 wrapper とし、`Taskfile.yml` に `build:android` を追加する。
2. SDK / JDK は明示 CLI、対応する環境変数、リポジトリ内 `.task/android`、標準の OS 別配置から解決する。CLI などで明示されたパスが不正ならエラーにし、別の場所へ黙って切り替えない。`JAVA_HOME` と `PATH` はビルド子プロセスに渡す環境だけで設定し、global toolchain を変更しない。
3. 既存の直接ビルド方式を保ち、`aapt2` で resource を compile / link、`javac` で全 Java source と既存 Java test を compile、2 件の test を実行、Java から D8 を直接起動して生成された全 `classes*.dex` を APK に追加、`zipalign`、Java から `apksigner` で署名・検証する。
4. 署名検証と reference APK との証明書照合が成功してから、一時 APK を出力先と同じ場所へ作り原子的に公開する。`--reference-apk` と証明書が異なる場合、または既存出力との署名互換性が確認できない場合は既存 APK を保持する。既存 keystore は上書きしない。中間物は成功・失敗のどちらでも finally / temporary-directory cleanup で削除する。
5. version 既定値を `7` / `1.6` とする。SDK/JDK の取得と APK build は別の作業にする。ビルド入口から SDK を自動取得したり SDK ライセンスへ自動同意したりしない。
6. 既存 Android アプリのライブラリ構成、package ID、画面・通信動作、配布方式の選択は本判断で変更しない。

## 検討した選択肢と棄却理由

### Windows PowerShell のみの実装を維持する

既存 Windows 入口を保てるが、Mac から同じビルド手順を実行できず、Spectre への依存を解消できないため採用しない。

### OS ごとにビルド手順を別々に実装する

Mac と Windows のビルド処理がずれていくため採用しない。共通 Python 本体へまとめ、既存 PowerShell 呼び出しを薄い wrapper として維持する。

### Gradle または追加 Android ライブラリへ移行する

現在の明示された Android build policy を変え、今回の「ビルドを Spectre から分離する」目的を越えるため採用しない。

## 適用範囲

- 既存 Android アプリの Mac ローカル APK build と、既存 PowerShell build 入口から呼ぶ共通処理。
- SDK / JDK のローカル解決、直接 build tool の順序、APK 署名の検証・公開安全性、既定 version 値。

## 適用しない範囲

- Android SDK の取得、SDK ライセンス同意、既存鍵の Mac への移動、Mac 鍵への切り替え。
- 実機への APK 送信・インストール、配布・公開、実際の APK build 成功の認定。
- Windows wrapper の実機互換性・別 OS の build 成功の保証。
- Gradle、追加 Android library、アプリの機能・認証・通信方式の変更。
- Spectre への SSH 接続、端末へのファイル送信、アプリのインストール。これらは本セッションでは実施していない。

## 期待する効果

- SDK / JDK をローカルに用意した後は Mac から同一のビルド本体を実行でき、通常の APK build に Spectre を必要としない。
- Windows 側の PowerShell 引数を維持しながら、処理の重複と OS 間の実装差を抑える。
- 既存 APK と署名が一致しない成果物による上書きを防ぎ、検証済み APK だけを出力先へ公開する。

## 受け入れる欠点・リスク

- Python interpreter が必要であり、Windows PowerShell wrapper の互換性は実機未確認である。
- SDK が未導入のため APK 実ビルドは未確認であり、Mac からの完成 APK 生成を達成済みとは扱わない。
- 現在の Mac debug key は既存 APK と一致しない。署名鍵の選択が決まるまでは既存アプリを更新できると保証しない。
- Android Build Tools の直接呼び出しはツール配置や版に依存する。選択版が変わった場合は構成と APK の検証をやり直す必要がある。

## 再検討条件

- Windows 実機で PowerShell wrapper の引数・終了コード・成果物が共通 Python 本体と一致しない場合。
- SDK / Build Tools の更新で直接起動している AAPT2、D8、zipalign、apksigner の配置や引数が変わった場合。
- Python runtime の維持が Mac または Windows の実行条件を満たさない場合。
- ユーザーが SDK 規約の同意、既存署名鍵の移動、または署名鍵切り替えについて判断した場合。各回答は対象のセットアップ・署名作業の許可として別途扱う。

## 関連する設計指針

登録済みの設計指針はない。既存 build policy を具体化する一つの方式選択であり、新しい汎用指針は追加しない。

## 関連 ADR

- [20260913-224011 SplatReplay 自身を常駐させ Android から利用し更新時だけ完全終了する](20260913-224011-SplatReplay自身を常駐させAndroidから利用し更新時だけ完全終了する.md)：Android アプリの利用・更新境界を定め、具体的な Android library / build 方式は未確定としていた。本 ADR は APK の build 手段だけを確定する。

## 置換・追補関係

- `20260913-224011` の Android build 手段を未確定としていた範囲に、既存直接 build tool を使う共通 Python 実装を追補する。
- 既存の Gradle / 追加 Android library を使わない方針、アプリの package ID・動作、認証・通信、配布と更新の判断は変更しない。
- SDK ライセンスと署名鍵の選択は回答待ちであり、本 ADR の採択や build 実装の完了から受諾を推定しない。

## 調査した根拠

### 指定された親トランスクリプト

- 指定済みの親トランスクリプト `rollout-2026-11-03T21-51-52-01a1a177-4c35-7d50-9d92-0e5f790699ec.jsonl` の ordinal 1229 からユーザー原文を取得した。関連する応答・設計助言・未回答の質問を同じトランスクリプト内で読み、別セッションは探索していない。
- SDK ライセンス同意と署名鍵の選択を尋ねる応答の後にユーザー回答はなく、両方を未決として記録した。
- 正式 design advisor は Python 標準ライブラリの共通本体と薄い PowerShell wrapper を今回の案として助言した。メインエージェントはこの方式を採用し、実装済みの構成と検証状態を報告した。

### リポジトリ内の根拠

- `docs/architecture/decisions/README.md`：原文取得、選択肢、未決事項、会話カバレッジ、保存前再走査、書き込み範囲に従った。
- `docs/resident-desktop.md`：SDK Platform 35 / Build Tools 35.0.0 / JDK 17 と Gradle・追加 library なしの既存方式を確認した。
- `scripts/build-android.py`、`scripts/build-android.ps1`、`Taskfile.yml`：共通 Python 処理、PowerShell 引数・終了コード wrapper、`build:android` 入口を確認した。
- `20260913-224011`：Android アプリの実装・利用方針と build 方式の境界を確認した。
- ビルド処理 4 tests、Mac JDK Java tests 2 件、Ruff / ty の成功、APK 実ビルド・Windows 互換性未確認はメインエージェントの報告である。RECORD 役がこれらを再実行した事実とは扱わない。

### 外部の公式根拠

- Android Developers, [AAPT2](https://developer.android.com/tools/aapt2)、参照日 2026-11-04：独自の build system からのコマンドライン利用と resource の compile / link を説明している。
- Android Developers, [D8](https://developer.android.com/tools/d8)、参照日 2026-11-04：Java bytecode を DEX bytecode に変換するツールの役割を説明している。
- Android Developers, [apksigner](https://developer.android.com/tools/apksigner)、参照日 2026-11-04：APK の署名・検証を行い、zipalign は署名前に行う必要があると説明している。
- Android Developers, [SDK Manager](https://developer.android.com/tools/sdkmanager)、参照日 2026-11-04：SDK package に必要な license acceptance を明示している。本 ADR はその同意を行わず、SDK 取得もしていない。

## ユーザー発言の原文

> spectreに依存せずにAndroidアプリ作れるようにして

## 会話カバレッジ

| 会話・判断要素 | ADR の対応節 | 点検結果 |
| --- | --- | --- |
| Spectre に依存せず Android APK を作りたい | 目的・問題、判断 1、適用範囲 | 既存アプリのローカル build 構造に範囲を限定した。 |
| 既存の直接 build 方式を保ち Mac で共通化 | 前提・制約、判断 1〜3、検討した選択肢 | Python 共通本体、薄い PowerShell wrapper、Taskfile 入口と既存方式を記録した。 |
| パス解決、SDK/JDK分離、署名安全性、子プロセス環境 | 判断 2〜5、リスク | 不正な明示パスの停止、atomic publish、version整合を記録した。 |
| SDK license と署名鍵の質問は未回答 | 前提・制約、適用しない範囲、置換・追補関係 | 未決の選択肢を確定判断へ読み替えていない。 |
| テストは pass だが APK実ビルド・Windows・端末検証は未確認 | 前提・制約、受け入れる欠点・リスク、調査した根拠 | 自動テスト結果と未確認の実環境結果を分けた。 |

## 記録時セルフレビュー

- 保存直前に指定親トランスクリプトのユーザー発言、設計助言、SDK・署名の未回答を再走査した。別セッションは探索していない。
- ユーザー原文をそのまま記録し、依頼範囲を既存 Android アプリの Spectre 非依存 build として整理した。
- Gradle・新 library を導入せず、SDK / JDK取得とbuildを分ける既存方針を保持した。
- SDK license 同意、keystore 移動、Mac 署名鍵への切り替えを未決として明記した。
- binary manifest version 値、実装テスト、未実施の APK・Windows・実機確認を根拠の出所と状態に分けた。
- 外部公式資料は該当する command-line tool と署名順の根拠に限り、プロジェクト判断をそれだけから導いていない。
- 書き込みは本 ADR 一件のみ。principles、コード、テスト、`AGENTS.md`、Git のステージ・コミットには触れていない。
