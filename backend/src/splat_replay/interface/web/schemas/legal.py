"""法的通知文書の読み取り API schema。"""

from __future__ import annotations

from pydantic import BaseModel


class LegalDocumentItem(BaseModel):
    """読み取り可能な文書を表す一覧項目。"""

    id: str
    name: str
