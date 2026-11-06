"""待機中の黒帯異常を観測し、回数を限定して映像入力を復旧する。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from splat_replay.application.interfaces import ConfigPort, LoggerPort
from splat_replay.application.interfaces.recording import (
    VideoInputRecoveryPort,
    VideoInputState,
)
from splat_replay.domain.models import Frame

# 1秒の確認窓で複数の取得フレームを判定するため、250ms間隔で観測する。
SAMPLE_INTERVAL_SECONDS = 0.25
CONFIRM_SECONDS = 1.0
RETRY_INTERVAL_SECONDS = 60.0
MAX_RECOVERY_ATTEMPTS = 2
HEALTHY_CONFIRM_SECONDS = 1.0


class RecordingVideoHealthService:
    """画面の種類を問わず黒帯と中央の映像で復旧し、後続画像で確認する。"""

    def __init__(
        self,
        recorder: VideoInputRecoveryPort,
        config: ConfigPort,
        classify_frame: Callable[[Frame], VideoInputState],
        logger: LoggerPort,
        enabled: Callable[[], bool] = lambda: True,
    ) -> None:
        self._recorder = recorder
        self._config = config
        self._classify_frame = classify_frame
        self._logger = logger
        self._enabled = enabled
        self._last_sample = float("-inf")
        self._bad_since: float | None = None
        self._healthy_since: float | None = None
        self._attempts = 0
        self._last_attempt = float("-inf")
        self._awaiting_verification = False

    def interrupt(self) -> None:
        """切断・停止・保守をまたいだ連続観測を無効にする。試行上限は保つ。"""
        self._bad_since = None
        self._healthy_since = None

    async def observe(
        self, frame: Frame, *, eligible: Callable[[], bool], now: float
    ) -> bool:
        """再選択したフレーム境界だけTrue。OBS操作完了を復旧成功とはしない。"""
        if not self._enabled():
            self.interrupt()
            return False
        if not eligible():
            self._bad_since = None
            if not self._awaiting_verification:
                return False
        if now - self._last_sample < SAMPLE_INTERVAL_SECONDS:
            return False
        if now - self._last_sample > SAMPLE_INTERVAL_SECONDS * 2:
            self.interrupt()
        self._last_sample = now
        state = await asyncio.to_thread(self._classify_frame, frame)
        if state != "pillarboxed":
            self._bad_since = None
            if self._awaiting_verification:
                # 暗転を正常復旧の証拠にしない。黒帯なしの映像を確認する。
                if state == "visible":
                    if self._healthy_since is None:
                        self._healthy_since = now
                    if now - self._healthy_since >= HEALTHY_CONFIRM_SECONDS:
                        self._awaiting_verification = False
                        self._attempts = 0
                        self._logger.info("映像入力の黒帯解消を確認しました")
                else:
                    self._healthy_since = None
            return False
        self._healthy_since = None
        if not eligible():
            return False
        if self._bad_since is None:
            self._bad_since = now
        if (
            now - self._bad_since < CONFIRM_SECONDS
            or self._attempts >= MAX_RECOVERY_ATTEMPTS
            or now - self._last_attempt < RETRY_INTERVAL_SECONDS
        ):
            return False
        # 解析中に録画開始・停止・保守へ遷移した場合は操作しない。
        if not self._enabled() or not eligible():
            self.interrupt()
            return False
        self._attempts += 1
        self._last_attempt = now
        self._bad_since = None
        self._logger.warning(
            "継続する左右の黒帯を検出したため映像入力を再選択します",
            attempt=self._attempts,
        )
        try:
            reselected = await self._recorder.reselect_video_input(
                self._config.get_capture_device_settings().name,
                can_recover=lambda: self._enabled() and eligible(),
            )
        except Exception as exc:
            self._logger.warning(
                "映像入力の再選択に失敗しました", error=str(exc)
            )
            return False
        self._awaiting_verification = reselected
        if not reselected:
            self._logger.warning(
                "安全条件を満たさないため映像入力の再選択を見送りました"
            )
        return reselected
