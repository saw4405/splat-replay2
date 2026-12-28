"""本体と作業プロセスの間で受け渡すファイル。

配布版では標準入出力が使えない環境があるため、作業フォルダのファイルで
やり取りする。書き途中を読ませないよう、別名で書いてから置き換える。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, cast

from splat_replay.application.interfaces.decoration_progress import (
    DecorationCard,
    DecorationFrame,
    DecorationPhase,
    DecorationSnapshot,
)
from splat_replay.application.interfaces.match_decoration import (
    Lineup,
    LineupMatch,
    MatchOutcome,
    MatchPast,
)
from splat_replay.domain.models.match_reading import MatchRule
from splat_replay.domain.models.match_story import (
    MatchRecord,
    Standing,
    Tally,
)
from splat_replay.domain.services.session_thumbnail import (
    Session,
    SessionMatch,
)

_Row = dict[str, object]
_JOB, _RESULT = "job.json", "result.json"
_THUMBNAIL = "thumbnail.json"
_PAUSE = "pause"
_STATUS = "status.json"


@dataclass(frozen=True)
class Job:
    source: Path
    output: Path
    assets_root: Path
    weapons_dir: Path
    parent_pid: int
    key: str
    rule: MatchRule | None = None  # 無ければ、録画のまま書き出す
    allies: tuple[str, ...] = ()
    enemies: tuple[str, ...] = ()
    tally: Tally = Tally(0, 0, 0)
    day: tuple[int, int] = (1, 1)
    past: MatchPast = MatchPast()
    opening: bool = False  # 冒頭に予告を付ける
    materials: Path | None = None  # サムネイル用の場面の置き場所
    shots: int = 0  # 抜いておく場面の数
    previews: Path | None = None  # 画面に見せる途中の絵の置き場所
    lineup: Lineup | None = None  # 射出まで並べる、同じ動画の全試合
    lineup_folder: Path | None = None  # 並べた映像を、試合をまたいで使い回す


@dataclass(frozen=True)
class ThumbnailJob:
    output: Path
    assets_root: Path
    parent_pid: int
    session: Session
    match_name: str
    rule_name: str
    match_icon: Path | None
    rule_icon: Path | None
    materials: tuple[Path, ...]  # 試合ごと。無い試合では、中身が無い
    used: tuple[str, ...]
    fixed: str | None
    previews: Path | None = None


@dataclass(frozen=True)
class Outcome:
    result: MatchOutcome = MatchOutcome()
    design: str | None = None  # サムネイルの案
    error: str | None = None


def _write(path: Path, data: object) -> None:
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(part, path)


def _read(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, PermissionError):
        return None


class JobFolder:
    """1つの作業のやり取りに使うフォルダ。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def props(self) -> Path:
        """録画から抜いた絵の置き場所。"""
        return self.root / "props"

    @property
    def log(self) -> Path:
        return self.root / "worker.log"

    def write_job(self, job: Job) -> None:
        _write(self.root / _JOB, asdict(job) | _paths(job))

    def read_job(self) -> Job:
        data = cast(dict[str, object], _read(self.root / _JOB))
        return Job(
            source=Path(str(data["source"])),
            output=Path(str(data["output"])),
            assets_root=Path(str(data["assets_root"])),
            weapons_dir=Path(str(data["weapons_dir"])),
            parent_pid=cast(int, data["parent_pid"]),
            key=str(data["key"]),
            rule=cast("MatchRule | None", data["rule"]),
            allies=tuple(cast(list[str], data["allies"])),
            enemies=tuple(cast(list[str], data["enemies"])),
            tally=Tally(**cast(dict[str, int], data["tally"])),
            day=cast("tuple[int, int]", tuple(cast(list[int], data["day"]))),
            past=_past(cast(_Row, data["past"])),
            opening=bool(data["opening"]),
            materials=_path(data["materials"]),
            shots=cast(int, data["shots"]),
            previews=_path(data["previews"]),
            lineup=_lineup(cast("_Row | None", data["lineup"])),
            lineup_folder=_path(data["lineup_folder"]),
        )

    def write_thumbnail_job(self, job: ThumbnailJob) -> None:
        _write(
            self.root / _THUMBNAIL,
            asdict(job)
            | {
                "output": str(job.output),
                "assets_root": str(job.assets_root),
                "match_icon": job.match_icon and str(job.match_icon),
                "rule_icon": job.rule_icon and str(job.rule_icon),
                "materials": [str(p) for p in job.materials],
                "previews": job.previews and str(job.previews),
            },
        )

    def read_thumbnail_job(self) -> ThumbnailJob | None:
        """サムネイルを作る依頼でなければ None。"""
        found = _read(self.root / _THUMBNAIL)
        if not isinstance(found, dict):
            return None
        data = cast(_Row, found)
        fixed = data["fixed"]
        session = cast("dict[str, list[dict[str, Any]]]", data["session"])
        return ThumbnailJob(
            output=Path(str(data["output"])),
            assets_root=Path(str(data["assets_root"])),
            parent_pid=cast(int, data["parent_pid"]),
            session=Session(
                tuple(SessionMatch(**m) for m in session["matches"])
            ),
            match_name=str(data["match_name"]),
            rule_name=str(data["rule_name"]),
            match_icon=_path(data["match_icon"]),
            rule_icon=_path(data["rule_icon"]),
            materials=tuple(
                Path(p) for p in cast(list[str], data["materials"])
            ),
            used=tuple(cast(list[str], data["used"])),
            fixed=None if fixed is None else str(fixed),
            previews=_path(data["previews"]),
        )

    def write_status(self, snapshot: _Row) -> None:
        _write(self.root / _STATUS, snapshot)

    def read_status(self) -> DecorationSnapshot | None:
        """途中の状態。まだ無いか読めなければ None。"""
        try:
            data = _read(self.root / _STATUS)
            if not isinstance(data, dict):
                return None
            row = cast(dict[str, Any], data)
            return DecorationSnapshot(
                cast(DecorationPhase, row["phase"]),
                int(row["done"]),
                int(row["total"]),
                tuple(DecorationFrame(**f) for f in row["frames"]),
                tuple(DecorationCard(**c) for c in row["cards"]),
                int(row["steps"]),
            )
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def write_outcome(self, outcome: Outcome) -> None:
        _write(self.root / _RESULT, asdict(outcome))

    def read_outcome(self) -> Outcome | None:
        data = _read(self.root / _RESULT)
        if not isinstance(data, dict):
            return None
        found = cast(_Row, data)
        error = found.get("error")
        result = cast(_Row, found["result"])
        record = cast("_Row | None", result["record"])
        return Outcome(
            MatchOutcome(
                tuple(cast(list[str], result["lines"])),
                record_from(record) if record else None,
            ),
            cast("str | None", found["design"]),
            None if error is None else str(error),
        )

    @property
    def paused(self) -> bool:
        return (self.root / _PAUSE).exists()

    def set_paused(self, paused: bool) -> None:
        if paused:
            (self.root / _PAUSE).touch()
        else:
            (self.root / _PAUSE).unlink(missing_ok=True)


def record_from(row: _Row) -> MatchRecord:
    points = cast("int | None", row["points"])
    pattern = cast("str | None", row["pattern"])
    life = cast(float, row["life"])
    return MatchRecord(str(row["key"]), pattern, points, life)


def _past(row: _Row) -> MatchPast:
    standing = cast("dict[str, Any] | None", row["standing"])
    return MatchPast(
        tuple(cast(list[str], row["lines"])),
        tuple(Tally(**t) for t in cast(list[dict[str, int]], row["recent"])),
        tuple(record_from(q) for q in cast(list[_Row], row["records"])),
        Standing(**standing) if standing else None,
    )


def _lineup(row: _Row | None) -> Lineup | None:
    if row is None:
        return None
    return Lineup(
        cast(int, row["index"]),
        tuple(
            LineupMatch(Path(str(m["video"])), cast("bool | None", m["won"]))
            for m in cast(list[_Row], row["matches"])
        ),
    )


def _paths(job: Job) -> _Row:
    """JSON にするため、パスを文字列に替えた項目。"""
    lineup = job.lineup
    return {
        "source": str(job.source),
        "output": str(job.output),
        "assets_root": str(job.assets_root),
        "weapons_dir": str(job.weapons_dir),
        "materials": job.materials and str(job.materials),
        "previews": job.previews and str(job.previews),
        "lineup": lineup
        and {
            "index": lineup.index,
            "matches": [
                {"video": str(m.video), "won": m.won} for m in lineup.matches
            ],
        },
        "lineup_folder": job.lineup_folder and str(job.lineup_folder),
    }


def _path(value: object) -> Path | None:
    return Path(str(value)) if value else None
