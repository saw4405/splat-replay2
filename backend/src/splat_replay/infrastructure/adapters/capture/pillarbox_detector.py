"""左右の黒帯と、その間の映像の有無を分類する。"""

from __future__ import annotations

import numpy as np

from splat_replay.application.interfaces.recording import VideoInputState
from splat_replay.domain.models import Frame


def classify_pillarbox_frame(frame: Frame) -> VideoInputState:
    """画面内容との照合や画像補正をせず、入力の黒帯状態を返す。"""
    if frame.ndim != 3 or frame.shape[2] != 3:
        return "unknown"
    height, width = frame.shape[:2]
    if height < 180 or width < 320:
        return "unknown"
    # 画面全体を毎回走査せず、各列の縦方向を約120点で確認する。
    samples = frame[:: max(1, height // 120)]
    black_columns = np.mean(np.max(samples, axis=2) <= 12, axis=0) >= 0.99
    content_columns = np.flatnonzero(~black_columns)
    if content_columns.size == 0:
        return "unknown"
    left = int(content_columns[0])
    right = width - 1 - int(content_columns[-1])
    content = frame[:, left : width - right]
    # 暗いホーム背景でも、アイコンなどの可視内容があれば映像ありとする。
    if float(np.mean(np.max(content[::8, ::8], axis=2) > 32)) < 0.05:
        return "unknown"
    # 暗転や全黒を復旧成功とせず、映像とほぼ全幅の表示を確認する。
    if max(left, right) <= width * 0.01:
        return "visible"
    # 一瞬の暗転、片側の余白、細い縁、極端に狭い画像を対象外にする。
    if not (0.08 <= left / width <= 0.20):
        return "unknown"
    if not (0.08 <= right / width <= 0.20):
        return "unknown"
    if abs(left - right) > width * 0.01:
        return "unknown"
    return "pillarboxed"
