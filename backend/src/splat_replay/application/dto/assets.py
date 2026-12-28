"""アセット管理関連のDTO定義。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


EditUploadState = Literal[
    "idle",
    "running",
    "cancelling",
    "cancelled",
    "succeeded",
    "failed",
]
EditedVideoSource = Literal["edited", "pending"]
EditedVideoThumbnailSource = Literal["edited", "recorded"]


@dataclass(frozen=True)
class RecordedVideoDTO:
    """録画済みビデオの情報を表すDTO。

    Attributes:
        video_id: ビデオID（base_dirからの相対パス、例: recorded/xxx.mp4）
        path: 動画ファイルの絶対パス（文字列）
        filename: ファイル名
        started_at: 録画開始時刻（ISO形式）
        game_mode: ゲームモード
        match: マッチ種別
        rule: ルール
        stage: ステージ
        rate: レート
        judgement: 勝敗
        kill: キル数
        death: デス数
        special: スペシャル数
        gold_medals: 金表彰数
        silver_medals: 銀表彰数
        allies: 味方4人のブキ
        enemies: 敵4人のブキ
        switch_capture_elapsed_seconds: 録画開始からSwitch動画保存通知までの経過秒
        hazard: 危険度（サーモンラン）
        golden_egg: 金イクラ数
        power_egg: イクラ数
        rescue: 救助数
        rescued: 救助された数
        has_subtitle: 字幕の有無
        has_thumbnail: サムネイルの有無
        duration_seconds: 動画の長さ（秒）
        size_bytes: ファイルサイズ（バイト）
    """

    video_id: str
    path: str
    filename: str
    started_at: str | None
    game_mode: str | None
    match: str | None
    rule: str | None
    stage: str | None
    rate: str | None
    judgement: str | None
    kill: int | None
    death: int | None
    special: int | None
    gold_medals: int | None
    silver_medals: int | None
    allies: list[str] | None
    enemies: list[str] | None
    hazard: int | None
    golden_egg: int | None
    power_egg: int | None
    rescue: int | None
    rescued: int | None
    has_subtitle: bool
    has_thumbnail: bool
    duration_seconds: float | None
    size_bytes: int | None
    switch_capture_elapsed_seconds: list[float] = field(default_factory=list)
    eligible_for_auto_processing: bool = True


@dataclass(frozen=True)
class EditedVideoDTO:
    """編集済みビデオの情報を表すDTO。

    Attributes:
        video_id: ビデオID（base_dirからの相対パス、例: edited/xxx.mkv）
        path: 動画ファイルの絶対パス（文字列）
        filename: ファイル名
        duration_seconds: 動画の長さ（秒）
        has_subtitle: 字幕の有無
        has_thumbnail: サムネイルの有無
        metadata: メタデータ辞書
        updated_at: 更新日時（ISO形式）
        size_bytes: ファイルサイズ（バイト）
        title: タイトル
        description: 説明
        source: 動画の種別（edited/pending）
        playable: 再生可能かどうか
        recorded_video_ids: 未生成動画に結合される録画済み動画ID
        thumbnail_source: サムネイル取得元（edited/recorded）
        thumbnail_filename: サムネイル取得に使うファイル名
    """

    video_id: str
    path: str
    filename: str
    duration_seconds: float | None
    has_subtitle: bool
    has_thumbnail: bool
    metadata: dict[str, str | None] | None
    updated_at: str | None
    size_bytes: int | None
    title: str | None
    description: str | None
    source: EditedVideoSource = "edited"
    playable: bool = True
    recorded_video_ids: tuple[str, ...] = ()
    thumbnail_source: EditedVideoThumbnailSource = "edited"
    thumbnail_filename: str | None = None


@dataclass(frozen=True)
class EditUploadStatusDTO:
    """編集・アップロード処理の状態を表すDTO。

    Attributes:
        state: 状態（idle/running/cancelling/cancelled/succeeded/failed）
        message: 状態メッセージ
        progress: 進捗率（0-100）
        sleep_after_upload_default: 保存済み設定の既定値
        sleep_after_upload_effective: 今回の処理で有効な値
        sleep_after_upload_overridden: 今回の処理で一時上書き中かどうか
    """

    state: EditUploadState
    message: str
    progress: int
    sleep_after_upload_default: bool
    sleep_after_upload_effective: bool
    sleep_after_upload_overridden: bool
