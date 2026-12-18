"""Recording session service - 録画セッションの制御。

Phase 4 Refactoring: Context は UseCase が単一所有し、Service は状態管理のみを担当。
"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from splat_replay.application.interfaces import (
    AudioInputHealthCheckResult,
    ClockPort,
    DomainEventPublisher,
    LoggerPort,
    RecorderWithTranscriptionPort,
    VideoAssetRepositoryPort,
)
from splat_replay.application.metadata import recording_metadata_to_dict
from splat_replay.application.interfaces.recording import (
    RecordingStartFailed,
    RecordingStartUnconfirmed,
)
from splat_replay.domain.events.recording_events import RecordingStartProblem
from splat_replay.application.services.recording.metadata_merger import (
    MetadataMerger,
)
from splat_replay.application.services.common.battle_history_service import (
    BattleHistoryService,
)
from splat_replay.application.services.recording.recording_context import (
    RecordingContext,
)
from splat_replay.application.services.recording.recording_audio_health import (
    RecordingAudioHealthService,
)
from splat_replay.domain.events import (
    RecordingAudioHealthChecked,
    RecordingCancelled,
    RecordingMetadataUpdated,
    RecordingPaused,
    RecordingResumed,
    RecordingStarted,
    RecordingStopped,
)
from splat_replay.domain.models import Frame, RecordingMetadata
from splat_replay.domain.models.result import BattleResult
from splat_replay.domain.services import (
    FrameAnalyzer,
    RecordEvent,
    RecordState,
    StateMachine,
)

if TYPE_CHECKING:
    from typing import Awaitable, Callable


class _WallClock:
    def now(self) -> float:
        return time.time()


PRE_START_AUDIO_HEALTH_SAMPLE_SECONDS = 0.35


class RecordingSessionService:
    """録画セッションの制御を担当するサービス。

    責務:
    - 状態遷移（StateMachine との同期）
    - Recorder 制御（start/pause/resume/stop/cancel）
    - メタデータ管理
    - ビデオアセット保存
    - 結果詳細の抽出（停止後）

    注意:
    - Context は UseCase が単一所有し、このサービスは参照のみ（状態管理のため）
    - 副作用（録画開始/停止等）はこのサービスで実行され、結果として context が更新される
    """

    def __init__(
        self,
        state_machine: StateMachine,
        recorder: RecorderWithTranscriptionPort,
        asset_repository: VideoAssetRepositoryPort,
        analyzer: FrameAnalyzer,
        logger: LoggerPort,
        context: RecordingContext,
        domain_publisher: DomainEventPublisher | None = None,
        battle_history_service: BattleHistoryService | None = None,
        clock: ClockPort | None = None,
        metadata_merger: MetadataMerger | None = None,
        audio_health: RecordingAudioHealthService | None = None,
    ):
        self.sm = state_machine
        self.recorder = recorder
        self.asset_repository = asset_repository
        self.analyzer = analyzer
        self.logger = logger
        self._ctx = context
        self._domain_publisher = domain_publisher
        self._battle_history_service = battle_history_service
        self._pending_stop_reason: Literal["stop", "cancel"] | None = None
        self._has_unfinished_stop = False
        self._start_in_progress = False
        self._start_unconfirmed = False
        self._started_event_published = False
        self._clock = clock or _WallClock()
        self._audio_health = audio_health
        self._last_audio_health_log_state: tuple[str, str] | None = None
        self._merger = metadata_merger or MetadataMerger()

        # StateMachine のリスナーを登録
        self.sm.add_listener(self._on_state_change)

        # Recorder のリスナーを登録
        self.recorder.add_status_listener(self._on_recorder_status_change)

    # ================================================================    # Properties
    # ================================================================
    @property
    def context(self) -> RecordingContext:
        """現在の録画コンテキストを取得する（UseCase から参照される）。"""
        return self._ctx

    @property
    def state(self) -> RecordState:
        """現在の録画状態を取得する。"""
        return self.sm.state

    @property
    def has_unfinished_stop(self) -> bool:
        """保存が完了していない停止処理の情報を保持している。"""
        return self._has_unfinished_stop

    @property
    def start_unconfirmed(self) -> bool:
        """録画開始中または開始結果を確認できていない。"""
        return self._start_in_progress or self._start_unconfirmed

    def update_context(self, context: RecordingContext) -> None:
        """コンテキストを更新する（UseCase から呼ばれる）。

        Note:
            UseCase が Context を単一所有し、Service には参照を渡す。
            Service 側の副作用（start/stop等）で context が更新された場合、
            UseCase は Service から最新の context を取得する必要がある。
        """
        self._ctx = context

    # ================================================================    # Setup / Teardown
    # ================================================================
    async def setup(self) -> None:
        """録画環境のセットアップ。"""
        await self.recorder.setup()

    async def teardown(self) -> None:
        """録画環境のクリーンアップ。"""
        await self.recorder.teardown()

    # ================================================================
    # 状態遷移
    # ================================================================
    async def _on_state_change(self, state: RecordState) -> None:
        """StateMachine の状態変更を通知する。"""
        self.logger.info("録画状態が変化しました", state=state.name)

    async def _on_recorder_status_change(
        self, status_message: str, *_: object
    ) -> None:
        """Recorder の状態変更を通知する。

        Args:
            status_message: 録画状態（"started", "paused", "resumed", "stopped"）
        """
        self.logger.debug("録画機器の状態", message=status_message)
        if not self._start_in_progress:
            self._start_unconfirmed = False

        # OBS手動開始を検出
        if (
            status_message == "started"
            and self.sm.state == RecordState.STOPPED
        ):
            self.logger.info(
                "外部操作で録画が開始されました。バトル状態に遷移します。"
            )
            # OBSから外部開始された場合も保存用の開始日時を補完する
            battle_started_at = self._ctx.battle_started_at
            if battle_started_at <= 0.0:
                battle_started_at = self._clock.now()
            metadata = self._ctx.metadata
            if metadata.started_at is None:
                metadata = replace(
                    metadata,
                    started_at=datetime.fromtimestamp(battle_started_at),
                )
            self._ctx = replace(
                self._ctx,
                metadata=metadata,
                battle_started_at=battle_started_at,
            )
            # StateMachine を RECORDING に遷移
            try:
                await self.sm.handle(RecordEvent.START)
            except Exception as e:
                self.logger.warning("状態遷移に失敗しました", error=str(e))
        # OBS手動一時停止を検出
        if (
            status_message == "paused"
            and self.sm.state == RecordState.RECORDING
        ):
            self.logger.info("外部操作で録画が一時停止されました。")
            # StateMachine を PAUSED に遷移
            try:
                await self.sm.handle(RecordEvent.PAUSE)
            except Exception as e:
                self.logger.warning("状態遷移に失敗しました", error=str(e))

        # OBS手動再開を検出
        if status_message == "resumed" and self.sm.state == RecordState.PAUSED:
            self.logger.info("外部操作で録画が再開されました。")
            # StateMachine を RECORDING に遷移
            try:
                await self.sm.handle(RecordEvent.RESUME)
            except Exception as e:
                self.logger.warning("状態遷移に失敗しました", error=str(e))

        # OBS手動停止を検出してリセット
        if (
            status_message == "stopped"
            and self.sm.state != RecordState.STOPPED
        ):
            self.logger.warning(
                "外部操作で録画が停止されました。状態をリセットします。"
            )
            # StateMachine を STOPPED に遷移
            try:
                await self.sm.handle(RecordEvent.STOP)
            except Exception as e:
                self.logger.warning(
                    "状態遷移に失敗しました（既に停止済みの可能性）",
                    error=str(e),
                )
            # Context をリセット
            await self.reset()

        # 録画状態イベントはOBSの状態通知で統一して発行する
        if not (
            self._start_in_progress
            and status_message in ("started", "stopped")
        ):
            self._publish_recorder_state_event(status_message)

    # ================================================================
    # 録画制御
    # ================================================================
    async def start(self) -> None:
        """録画を開始する。"""
        if self.sm.state is not RecordState.STOPPED:
            self.logger.warning("Recording already started")
            return
        started_at = self._clock.now()
        metadata = self._ctx.metadata
        if metadata.started_at is None:
            metadata = replace(
                metadata,
                started_at=datetime.fromtimestamp(started_at),
            )
        self._ctx = replace(
            self._ctx,
            metadata=metadata,
            battle_started_at=started_at,
        )
        self._start_in_progress = True
        try:
            await self.sm.handle(RecordEvent.START)
            await self.recorder.start()
            if self.sm.state is RecordState.STOPPED:
                raise RecordingStartFailed("録画を開始できませんでした")
        except RecordingStartFailed:
            if self.sm.state is not RecordState.STOPPED:
                await self.sm.handle(RecordEvent.STOP)
            await self.reset()
            if self._domain_publisher:
                self._domain_publisher.publish_domain_event(
                    RecordingStartProblem(status="failed")
                )
            raise
        except RecordingStartUnconfirmed:
            self._start_unconfirmed = True
            if self._domain_publisher:
                self._domain_publisher.publish_domain_event(
                    RecordingStartProblem(status="unknown")
                )
            raise
        except Exception as exc:
            await self._rollback_failed_start(exc)
            self._start_unconfirmed = self.sm.state is not RecordState.STOPPED
            if self._domain_publisher:
                self._domain_publisher.publish_domain_event(
                    RecordingStartProblem(status="unknown")
                )
            raise
        finally:
            self._start_in_progress = False
        self._publish_recorder_state_event("started")

    async def _rollback_failed_start(self, start_error: Exception) -> None:
        """OBSの実状態を停止処理で照合し、確認できた時だけ戻す。"""
        self._pending_stop_reason = "cancel"
        try:
            await self.recorder.cancel()
        except Exception as rollback_error:
            if self.sm.state is RecordState.STOPPED:
                await self.reset()
                return
            self.logger.error(
                "OBS録画の開始結果を確認できないためRECORDINGを維持します",
                start_error=str(start_error),
                rollback_error=str(rollback_error),
            )
            return
        if self.sm.state is not RecordState.STOPPED:
            await self.sm.handle(RecordEvent.STOP)
        await self.reset()

    async def prepare_transcription(self) -> None:
        """Switch ARMED後に文字起こしを事前構築する。"""
        await self.recorder.prepare_transcription()

    async def check_audio_health(self) -> None:
        """現在の実機準備状態に応じて音声を確認し、UIへ通知する。"""
        if self._audio_health is None or self._domain_publisher is None:
            return
        result = await self._audio_health.check(
            sample_duration_seconds=PRE_START_AUDIO_HEALTH_SAMPLE_SECONDS,
        )
        self.publish_audio_health_result(result)

    async def observe_audio_health(
        self,
    ) -> AsyncGenerator[AudioInputHealthCheckResult, None]:
        """OBS 音声状態の窓ごとの結果を返す。"""
        if self._audio_health is None:
            return
        observations = self._audio_health.observe()
        try:
            async for result in observations:
                yield result
        finally:
            await observations.aclose()

    def publish_audio_health_result(
        self, result: AudioInputHealthCheckResult
    ) -> None:
        """音声状態をUIへ通知し、同じ状態の警告ログを抑える。"""
        if self._domain_publisher is None:
            return
        self._domain_publisher.publish_domain_event(
            RecordingAudioHealthChecked(
                input_name=result.input_name,
                status=result.status,
                healthy=result.healthy,
                short_message=result.short_message,
                details=result.details,
                peak_db=result.peak_db,
            )
        )
        state = (result.input_name, result.status)
        if not result.healthy and state != self._last_audio_health_log_state:
            self.logger.warning(
                "OBS audio health warning",
                input_name=result.input_name,
                status=result.status,
                details=result.details,
            )
        self._last_audio_health_log_state = state

    async def pause(self) -> None:
        """録画を一時停止する。"""
        if self.sm.state is not RecordState.RECORDING:
            self.logger.warning("Recording not in progress")
            return
        await self.sm.handle(RecordEvent.PAUSE)
        await self.recorder.pause()

    async def resume(self) -> None:
        """録画を再開する。"""
        if self.sm.state is not RecordState.PAUSED:
            self.logger.warning("Recording not paused")
            return
        await self.sm.handle(RecordEvent.RESUME)
        await self.recorder.resume()

    async def cancel(self) -> None:
        """録画を中止する（ファイル削除）。"""
        self._pending_stop_reason = "cancel"
        await self.sm.handle(RecordEvent.STOP)
        await self.recorder.cancel()
        await self.reset()

    async def stop(
        self, get_result_frame: Callable[[], Awaitable[Frame | None]]
    ) -> None:
        """録画を停止し、ビデオアセットを保存する。

        Args:
            get_result_frame: 結果フレーム取得関数（結果画面がない場合に使用）
        """
        if self.sm.state is RecordState.STOPPED:
            self.logger.warning("No recording found")
            return

        self._pending_stop_reason = "stop"
        self._has_unfinished_stop = True
        await self.sm.handle(RecordEvent.STOP)
        video, srt = await self.recorder.stop()
        self.logger.info("録画を停止", video=str(video))
        if video is None:
            self.logger.error("Recording failed")
            return

        # 結果フレームの取得
        if self._ctx.result_frame is None:
            frame = await get_result_frame()
            if frame is not None:
                self._ctx = replace(self._ctx, result_frame=frame)

        # 結果フレームから詳細情報を抽出（停止後の非ブロッキング処理）
        await self._extract_and_apply_result()

        asset = self.asset_repository.save_recording(
            video=video,
            srt=srt,
            screenshot=self._ctx.result_frame,
            metadata=self._ctx.metadata,
        )
        self.logger.info("ビデオアセットを保存", asset=str(asset))
        if self._battle_history_service is not None:
            self._battle_history_service.sync_recording(
                asset.video, self._ctx.metadata
            )

        # 録画停止後、次のバトル検出のためにコンテキストをリセット
        await self.reset()
        self._has_unfinished_stop = False

    async def _extract_and_apply_result(self) -> None:
        """結果フレームから詳細情報を抽出し、メタデータに適用する。"""
        if (
            self._ctx.result_frame is None
            or self._ctx.metadata.result is not None
        ):
            return

        base_metadata = self._ctx.metadata
        manual_fields = self._ctx.manual_fields
        pending_result_updates = self._ctx.pending_result_updates
        result = await self.analyzer.extract_session_result(
            self._ctx.result_frame, self._ctx.metadata.game_mode
        )
        if result is None or not isinstance(result, BattleResult):
            return

        updated_metadata = replace(base_metadata, result=result)
        candidate_rate = self._ctx.rate_candidate_for(result.match)
        if candidate_rate is not None:
            updated_metadata = replace(updated_metadata, rate=candidate_rate)
        if manual_fields:
            updated_metadata = self._merger.apply_manual_overrides(
                current=base_metadata,
                updated=updated_metadata,
                manual_fields=manual_fields,
            )
        if pending_result_updates:
            updated_metadata, applied_fields = (
                self._merger.apply_pending_result_updates(
                    updated_metadata,
                    pending_result_updates,
                    manual_fields,
                )
            )
            if applied_fields:
                manual_fields = manual_fields.union(applied_fields)
            pending_result_updates = {}
        self._ctx = replace(
            self._ctx,
            metadata=updated_metadata,
            manual_fields=manual_fields,
            pending_result_updates=pending_result_updates,
        )
        self.logger.info(
            "結果詳細を取得",
            match=str(result.match),
            rule=str(result.rule),
            stage=str(result.stage),
            kill=result.kill,
            death=result.death,
            special=result.special,
        )
        # メタデータ更新通知
        if self._domain_publisher:
            self._domain_publisher.publish_domain_event(
                RecordingMetadataUpdated(
                    metadata=recording_metadata_to_dict(self._ctx.metadata)
                )
            )

    async def reset(self) -> None:
        """メタデータをリセットする。"""
        from splat_replay.domain.models import RecordingMetadata

        self._ctx = RecordingContext(
            metadata=RecordingMetadata(game_mode=self._ctx.metadata.game_mode)
        )
        self.logger.info("メタデータをリセット")
        # Note: リセット時は RecordingMetadataUpdated を発行しない
        # フロントエンドは録画状態のSTOPPEDでメタデータをリセットする

    async def reset_metadata(self) -> None:
        """メタデータをリセットする（reset のエイリアス）。"""
        await self.reset()

    def _publish_recorder_state_event(self, status_message: str) -> None:
        """OBSの録画状態イベントをドメインイベントとして発行する。"""
        if self._domain_publisher is None:
            return

        if status_message == "started":
            if self._started_event_published:
                return
            self._started_event_published = True
            event = RecordingStarted(
                session_id="current",
                game_mode=(
                    self._ctx.metadata.game_mode.name
                    if self._ctx.metadata.game_mode
                    else None
                ),
                rate=(
                    str(self._ctx.metadata.rate)
                    if self._ctx.metadata.rate
                    else None
                ),
            )
        elif status_message == "paused":
            event = RecordingPaused(session_id="current")
        elif status_message == "resumed":
            event = RecordingResumed(session_id="current")
        elif status_message == "stopped":
            self._started_event_published = False
            if self._pending_stop_reason == "cancel":
                event = RecordingCancelled(session_id="current")
            else:
                duration = (
                    self._clock.now() - self._ctx.battle_started_at
                    if self._ctx.battle_started_at
                    else None
                )
                event = RecordingStopped(
                    session_id="current",
                    duration_seconds=duration,
                )
            self._pending_stop_reason = None
        else:
            return

        self._domain_publisher.publish_domain_event(event)

    def publish_metadata_updated(self, metadata: RecordingMetadata) -> None:
        """メタデータ更新イベントを発行する。"""
        if self._domain_publisher is None:
            return
        self._domain_publisher.publish_domain_event(
            RecordingMetadataUpdated(
                metadata=recording_metadata_to_dict(metadata)
            )
        )

    # ================================================================
    # クエリ
    # ================================================================
    @property
    def metadata(self) -> RecordingMetadata:
        """現在のメタデータを返す。"""
        return self._ctx.metadata
