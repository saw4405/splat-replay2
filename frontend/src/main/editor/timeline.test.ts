import { describe, expect, it } from 'vitest';
import {
  duplicateClips,
  newClip,
  newTrack,
  moveClipsAcrossTracks,
  placeClip,
  rippleDelete,
  snapMoveDelta,
  splitClip,
  trimClip,
} from './timeline';

describe('タイムライン編集', () => {
  it('分割後も元素材の範囲とタイムライン上の位置が連続する', () => {
    const clip = newClip(
      { id: 'a', name: '映像', kind: 'video', duration_seconds: 10, url: '/a' },
      30,
      60
    );
    clip.source_frame = 12;
    const [left, right] = splitClip(clip, 150);
    expect([
      left.start_frame,
      left.duration_frames,
      right.start_frame,
      right.duration_frames,
      right.source_frame,
    ]).toEqual([30, 120, 150, 480, 132]);
    expect(right.id).not.toBe(left.id);
  });
  it('効果を引き継げない分割を拒否する', () => {
    const clip = newClip(null, 0, 60);
    clip.fade_in_frames = 10;
    expect(() => splitClip(clip, 60)).toThrow('分割できません');
  });
  it('リップル削除で後続だけを削除した長さ分だけ詰める', () => {
    const track = newTrack('video');
    const first = newClip(null, 0, 60);
    const middle = newClip(null, 400, 60);
    const last = newClip(null, 800, 60);
    track.clips = [first, middle, last];
    rippleDelete(track, new Set([middle.id]));
    expect(track.clips.map((clip) => clip.start_frame)).toEqual([0, 500]);
  });
  it('再生位置に挿入すると既存クリップを分割して後ろへ送る', () => {
    const track = newTrack('video');
    const existing = newClip(null, 0, 60);
    const inserted = newClip(null, 120, 60);
    track.clips = [existing];
    const placed = placeClip(track, inserted, 'insert');
    expect(
      placed.clips
        .sort((a, b) => a.start_frame - b.start_frame)
        .map((clip) => [clip.start_frame, clip.duration_frames])
    ).toEqual([
      [0, 120],
      [120, 300],
      [420, 180],
    ]);
    expect(track.clips).toHaveLength(1);
  });
  it('上書きは指定範囲だけを置き換える', () => {
    const track = newTrack('video');
    track.clips = [newClip(null, 0, 60)];
    const inserted = newClip(null, 60, 60);
    inserted.duration_frames = 120;
    const placed = placeClip(track, inserted, 'overwrite');
    expect(
      placed.clips
        .sort((a, b) => a.start_frame - b.start_frame)
        .map((clip) => [clip.start_frame, clip.duration_frames])
    ).toEqual([
      [0, 60],
      [60, 120],
      [180, 120],
    ]);
  });
  it('トラック間の移動は衝突を拒否し、元のタイムラインを変更しない', () => {
    const a = newTrack('video');
    const b = newTrack('video');
    const one = newClip(null, 0, 60);
    const two = newClip(null, 0, 60);
    a.clips = [one];
    b.clips = [two];
    expect(() => moveClipsAcrossTracks([a, b], [one.id], 1)).toThrow('重なる');
    expect(a.clips).toHaveLength(1);
    expect(b.clips).toHaveLength(1);
    b.clips = [];
    const moved = moveClipsAcrossTracks([a, b], [one.id], 1);
    expect(moved[0].clips).toHaveLength(0);
    expect(moved[1].clips[0].id).toBe(one.id);
  });
  it('ドラッグの端を近い境界に吸着し、遠い境界は無視する', () => {
    expect(snapMoveDelta(97, [{ start: 0, end: 50 }], [100, 300], 5)).toBe(100);
    expect(snapMoveDelta(90, [{ start: 0, end: 50 }], [100, 300], 5)).toBe(90);
    expect(snapMoveDelta(-2, [{ start: 2, end: 10 }], [-1], 5)).toBe(-2);
  });
  it('グループの複製は素材と字幕の関連を保ち、末尾へまとめる', () => {
    const first = newTrack('video');
    const second = newTrack('audio');
    const a = newClip(
      { id: 'movie', name: '映像', kind: 'video', duration_seconds: 5, url: '/movie' },
      20,
      60
    );
    const b = newClip(
      { id: 'voice', name: '音声', kind: 'audio', duration_seconds: 5, url: '/voice' },
      30,
      60
    );
    a.group_id = 'group';
    b.group_id = 'group';
    first.clips = [a];
    second.clips = [b];
    const timeline = {
      fps: 60,
      width: 1920,
      height: 1080,
      tracks: [first, second],
      captions: [{ id: 'caption', clip_id: a.id, start_frame: 40, end_frame: 50, text: '字幕' }],
      markers: [],
    };
    const result = duplicateClips(timeline, [a.id, b.id]);
    const [newA, newB] = [result.timeline.tracks[0].clips[1], result.timeline.tracks[1].clips[1]];
    expect(newA).toMatchObject({ asset_id: 'movie', start_frame: 330 });
    expect(newB).toMatchObject({ asset_id: 'voice', start_frame: 340, group_id: newA.group_id });
    expect(newA.group_id).not.toBe('group');
    expect(result.timeline.captions[1]).toMatchObject({
      clip_id: newA.id,
      start_frame: 350,
      end_frame: 360,
    });
    expect(timeline.tracks[0].clips).toHaveLength(1);
  });
});

it('両端トリムで素材位置を維持し、素材外への延長を防ぐ', () => {
  const clip = newClip(
    { id: 'v', name: '映像', kind: 'video', duration_seconds: 10, url: '/v' },
    60,
    60
  );
  clip.duration_frames = 300;
  const left = trimClip(clip, 'start', 120, 600);
  expect(left).toMatchObject({ start_frame: 120, duration_frames: 240, source_frame: 60 });
  expect(trimClip(clip, 'end', 900, 600)).toEqual(clip);
  expect(trimClip(left, 'start', 60, 600)).toMatchObject({
    start_frame: 60,
    duration_frames: 300,
    source_frame: 0,
  });
  expect(() => trimClip({ ...clip, group_id: 'g' }, 'end', 300)).toThrow('グループ');
});
