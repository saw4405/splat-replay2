import pytest

from splat_replay.domain.config.video_edit import (
    EditCompositionSettings,
    EditSequenceItem,
)
from splat_replay.domain.models.editing_timeline import TimelineCaption
from splat_replay.domain.services.timeline_composer import (
    BattleTimelineSource,
    TimelineComposer,
    TimelineSource,
)


def test_default_keeps_battle_and_timing() -> None:
    battle = BattleTimelineSource(
        TimelineSource("recording", "試合", "video", 10),
        (TimelineCaption("c1", 40, 60, "字幕"),),
        ((30, 50),),
    )
    timeline = TimelineComposer(EditCompositionSettings(), {}, fps=10).build(
        [battle]
    )
    assert timeline.duration_frames == 100
    assert [(cue.start_frame, cue.end_frame) for cue in timeline.captions] == [
        (40, 60)
    ]


@pytest.mark.parametrize(
    ("mode", "positions", "subtitle_ranges"),
    [
        (
            "cut",
            [(30, 0, 20, False), (20, 50, 50, False)],
            [(22, 42), (50, 62)],
        ),
        (
            "speed",
            [(30, 0, 20, False), (5, 30, 50, True), (20, 50, 55, False)],
            [(22, 42), (55, 67)],
        ),
    ],
)
def test_death_edit_preserves_captions_and_ignores_unbounded_interval(
    mode: str,
    positions: list[tuple[int, int, int, bool]],
    subtitle_ranges: list[tuple[int, int]],
) -> None:
    # 独立した字幕がカット前後に残ることと、元動画より長い区間を除外することを守る。
    battle = BattleTimelineSource(
        TimelineSource("recording", "試合", "video", 7),
        (
            TimelineCaption("a", 2, 22, "前"),
            TimelineCaption("b", 50, 62, "後"),
        ),
        ((30, 50), (65, 71)),
    )
    settings = EditCompositionSettings.parse_obj(
        {
            "death_mode": mode,
            "opening": [{"visual_asset_id": "opening"}],
        }
    )
    timeline = TimelineComposer(
        settings,
        {"opening": TimelineSource("opening", "画像", "image", None)},
        fps=10,
    ).build([battle])
    assert [
        (clip.duration_frames, clip.source_frame, clip.start_frame, clip.muted)
        for clip in timeline.tracks[0].clips[1:]
    ] == positions
    assert [
        (cue.start_frame, cue.end_frame) for cue in timeline.captions
    ] == subtitle_ranges


def test_standalone_transition_between_battles() -> None:
    settings = EditCompositionSettings(
        between_battles=[
            EditSequenceItem(transition="dissolve", transition_seconds=1)
        ]
    )
    battles = [
        BattleTimelineSource(TimelineSource(str(i), "試合", "video", 10))
        for i in range(2)
    ]
    timeline = TimelineComposer(settings, {}, fps=10).build(battles)
    first, second = timeline.tracks[0].clips
    assert second.transition is not None
    assert (
        first.end_frame - second.start_frame
        == second.transition.duration_frames
        == 10
    )


def test_missing_asset_blocks_editing() -> None:
    settings = EditCompositionSettings(
        opening=[EditSequenceItem(visual_asset_id="missing")]
    )
    with pytest.raises(ValueError, match="missing"):
        TimelineComposer(settings, {}).build([])
