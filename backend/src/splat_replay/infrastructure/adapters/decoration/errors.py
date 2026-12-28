"""演出を付けられない録画を表す例外。"""


class DecorationError(RuntimeError):
    """読み取りや描画ができず、この試合に演出を付けられない。"""
