import { describe, expect, it } from 'vitest';
import type { Timeline } from '../api/editingProjects';
import { syncLinkedCaptions } from './captions';
import { newClip, newTrack, placeClip, splitClip } from './timeline';

function timeline(): Timeline {
  const clip = newClip(
    { id: 'source', name: '録画', kind: 'video', duration_seconds: 10, url: '/source' },
    100,
    60
  );
  const track = newTrack('video');
  track.clips = [clip];
  return {
    fps: 60,
    width: 1920,
    height: 1080,
    tracks: [track],
    captions: [{ id: 'caption', clip_id: clip.id, start_frame: 160, end_frame: 220, text: '字幕' }],
    markers: [],
  };
}
const clone = (value: Timeline): Timeline => JSON.parse(JSON.stringify(value)) as Timeline;
describe('録画に紐づく字幕', () => {
  it('クリップの移動と速度変更に応じて字幕を配置する', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    clip.start_frame = 200;
    clip.speed = 2;
    expect(syncLinkedCaptions(before, after)).toEqual([
      expect.objectContaining({ start_frame: 230, end_frame: 260, clip_id: clip.id }),
    ]);
  });
  it('トリムした範囲に字幕を合わせ、範囲外なら外す', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    clip.source_frame = 90;
    clip.duration_frames = 40;
    expect(syncLinkedCaptions(before, after)).toEqual([
      expect.objectContaining({ start_frame: 100, end_frame: 130 }),
    ]);
    clip.source_frame = 150;
    expect(syncLinkedCaptions(before, after)).toEqual([]);
  });
  it('分割をまたぐ字幕を両方のクリップに紐づける', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    const parts = splitClip(clip, 190);
    after.tracks[0].clips = parts;
    const captions = syncLinkedCaptions(before, after, { [clip.id]: parts.map((part) => part.id) });
    expect(captions).toHaveLength(2);
    expect(captions.map((item) => [item.start_frame, item.end_frame, item.clip_id])).toEqual([
      [160, 190, parts[0].id],
      [190, 220, parts[1].id],
    ]);
    expect(captions[0].id).not.toBe(captions[1].id);
  });
  it('挿入時に分割される字幕を後半のクリップへ付け替える', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    const inserted = newClip(null, 150, 60);
    inserted.duration_frames = 60;
    const origins: Record<string, string[]> = {};
    after.tracks[0] = placeClip(after.tracks[0], inserted, 'insert', origins);
    const captions = syncLinkedCaptions(before, after, origins);
    expect(captions).toHaveLength(1);
    expect(captions[0]).toMatchObject({
      start_frame: 220,
      end_frame: 280,
      clip_id: origins[clip.id][1],
    });
  });
  it('逆再生・静止区間へも素材時間で変換する', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    clip.source_frame = 180;
    clip.speed = -1;
    expect(syncLinkedCaptions(before, after)).toEqual([
      expect.objectContaining({ start_frame: 160, end_frame: 220 }),
    ]);
    clip.source_frame = 80;
    clip.speed = 0;
    expect(syncLinkedCaptions(before, after)).toEqual([
      expect.objectContaining({ start_frame: 100, end_frame: 700 }),
    ]);
  });
  it('手動でリンク解除した字幕は移動せず、削除したクリップの字幕は残さない', () => {
    const before = timeline();
    const after = clone(before);
    after.captions[0].clip_id = null;
    after.tracks[0].clips[0].start_frame = 200;
    expect(syncLinkedCaptions(before, after)).toEqual(after.captions);
    after.captions[0].clip_id = before.captions[0].clip_id;
    after.tracks[0].clips = [];
    expect(syncLinkedCaptions(before, after)).toEqual([]);
  });
  it('速度区間の変化をまたぐ字幕を連続して移す', () => {
    const before = timeline();
    const after = clone(before);
    const clip = after.tracks[0].clips[0];
    clip.speed_segments = [
      { duration_frames: 100, speed: 1 },
      { duration_frames: 500, speed: 2 },
    ];
    expect(syncLinkedCaptions(before, after)).toEqual([
      expect.objectContaining({ start_frame: 160, end_frame: 210 }),
    ]);
  });
  it('上書き範囲を除いた字幕を前後のクリップへ引き継ぐ', () => {
    const before = timeline();
    const after = clone(before);
    const old = after.tracks[0].clips[0];
    const inserted = newClip(null, 180, 60);
    inserted.duration_frames = 20;
    const origins: Record<string, string[]> = {};
    after.tracks[0] = placeClip(after.tracks[0], inserted, 'overwrite', origins);
    const captions = syncLinkedCaptions(before, after, origins);
    expect(captions.map((item) => [item.start_frame, item.end_frame, item.clip_id])).toEqual([
      [160, 180, origins[old.id][0]],
      [200, 220, origins[old.id][1]],
    ]);
    expect(before.captions).toHaveLength(1);
  });
});
