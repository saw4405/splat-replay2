"""重い処理を、録画中は止めておくための合図。"""

from __future__ import annotations

from typing import Protocol


class Gate(Protocol):
    def wait(self) -> object:
        """進めてよくなるまで待つ。"""
        ...


class OpenGate:
    """いつでも進めてよい。"""

    def wait(self) -> None:
        return None
