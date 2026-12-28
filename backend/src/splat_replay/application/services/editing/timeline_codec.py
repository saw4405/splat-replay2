"""JSON から検証済みのタイムライン値オブジェクトを組み立てる。"""

from __future__ import annotations

from dataclasses import MISSING, fields, is_dataclass
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from pydantic import parse_obj_as

from splat_replay.domain.models.editing_timeline import Timeline


def _decode(value: Any, target: Any) -> Any:
    origin = get_origin(target)
    if origin is tuple:
        if not isinstance(value, (list, tuple)):
            raise ValueError("配列を指定してください")
        item_type = get_args(target)[0]
        return tuple(_decode(item, item_type) for item in value)
    if origin in (Union, UnionType):
        args = get_args(target)
        if value is None and type(None) in args:
            return None
        return _decode(
            value, next(arg for arg in args if arg is not type(None))
        )
    if isinstance(target, type) and is_dataclass(target):
        if not isinstance(value, dict):
            raise ValueError("オブジェクトを指定してください")
        declared = {field.name: field for field in fields(target)}
        if set(value) - set(declared):
            raise ValueError("不明なタイムライン項目があります")
        hints = get_type_hints(target)
        data = {
            name: _decode(item, hints[name]) for name, item in value.items()
        }
        if any(
            name not in data
            and field.default is MISSING
            and field.default_factory is MISSING
            for name, field in declared.items()
        ):
            raise ValueError("必要なタイムライン項目がありません")
        return target(**data)
    return parse_obj_as(target, value)


def decode_timeline(value: dict[str, Any]) -> Timeline:
    return _decode(value, Timeline)
