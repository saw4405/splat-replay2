import type { Asset, Clip, Timeline, Track } from '../api/editingProjects';

const id = (): string => crypto.randomUUID();
export function newTrack(kind: Track['kind']): Track {
  return {
    id: id(),
    name: kind === 'video' ? '映像' : '音声',
    kind,
    clips: [],
    muted: false,
    hidden: false,
    locked: false,
  };
}
export function newClip(asset: Asset | null, start: number, fps: number): Clip {
  return {
    id: id(),
    name: asset?.name ?? 'テキスト',
    kind: asset?.kind ?? 'text',
    asset_id: asset?.id ?? null,
    start_frame: start,
    duration_frames: Math.max(1, Math.round((asset?.duration_seconds || 5) * fps)),
    source_frame: 0,
    speed: 1,
    speed_segments: [],
    text: '',
    style: {
      font_size: 64,
      color: '#FFFFFF',
      outline_color: '#000000',
      outline_width: 2,
      background_color: 'transparent',
      font_family: 'sans-serif',
    },
    transform: {
      x: 0,
      y: 0,
      scale: 1,
      rotation: 0,
      opacity: 1,
      crop_left: 0,
      crop_top: 0,
      crop_right: 0,
      crop_bottom: 0,
      brightness: 0,
      saturation: 1,
      contrast: 1,
      blur: 0,
    },
    volume: 1,
    muted: false,
    fade_in_frames: 0,
    fade_out_frames: 0,
    keyframes: [],
    transition: null,
    group_id: null,
  };
}
export const trackEnd = (track: Track): number =>
  Math.max(0, ...track.clips.map((clip) => clip.start_frame + clip.duration_frames));
export const formatTime = (frame: number, fps: number): string => {
  const seconds = Math.floor(frame / fps);
  return `${Math.floor(seconds / 60)
    .toString()
    .padStart(2, '0')}:${(seconds % 60).toString().padStart(2, '0')}.${Math.floor(
    ((frame % fps) * 100) / fps
  )
    .toString()
    .padStart(2, '0')}`;
};

/** 効果の連続性を保証できるクリップだけを分割する。 */
export function splitClip(clip: Clip, frame: number): [Clip, Clip] {
  const offset = frame - clip.start_frame;
  if (offset <= 0 || offset >= clip.duration_frames)
    throw new Error('クリップの途中に再生位置を合わせてください');
  if (
    clip.group_id ||
    clip.transition ||
    clip.speed_segments.length ||
    clip.keyframes.length ||
    clip.fade_in_frames ||
    clip.fade_out_frames
  ) {
    throw new Error(
      'グループ、速度区間、キーフレーム、フェード、トランジションのあるクリップは分割できません'
    );
  }
  const source = clip.source_frame + offset * clip.speed;
  if (!Number.isInteger(source) || source < 0)
    throw new Error('この位置では素材のフレームを正確に分割できません');
  const left = JSON.parse(JSON.stringify(clip)) as Clip;
  const right = JSON.parse(JSON.stringify(clip)) as Clip;
  left.duration_frames = offset;
  right.id = id();
  right.start_frame = frame;
  right.duration_frames = clip.duration_frames - offset;
  right.source_frame = clip.kind === 'text' || clip.kind === 'image' ? clip.source_frame : source;
  return [left, right];
}

/** 選択クリップの時間を詰め、残りの順序を保つ。 */
export function rippleDelete(track: Track, selected: Set<string>): void {
  if (track.locked && track.clips.some((clip) => selected.has(clip.id)))
    throw new Error('ロックされたトラックを解除してください');
  const removed = track.clips.filter((clip) => selected.has(clip.id));
  if (!removed.length) return;
  if (track.clips.some((clip) => clip.transition))
    throw new Error('トランジションのあるトラックではリップル削除できません');
  const ordered = [...track.clips].sort((a, b) => a.start_frame - b.start_frame);
  if (
    ordered.some(
      (clip, index) =>
        index > 0 &&
        ordered[index - 1].start_frame + ordered[index - 1].duration_frames > clip.start_frame
    )
  )
    throw new Error('重なったクリップはリップル削除できません');
  track.clips = track.clips.filter((clip) => !selected.has(clip.id));
  for (const clip of track.clips) {
    clip.start_frame -= removed
      .filter((item) => item.start_frame + item.duration_frames <= clip.start_frame)
      .reduce((total, item) => total + item.duration_frames, 0);
  }
}

/** 挿入または上書きを選択トラックだけに適用する。元のトラックは変更しない。 */
export function placeClip(
  track: Track,
  incoming: Clip,
  mode: 'insert' | 'overwrite',
  origins: Record<string, string[]> = {}
): Track {
  if (track.locked) throw new Error('ロックされたトラックを解除してください');
  const copy = JSON.parse(JSON.stringify(track)) as Track;
  const start = incoming.start_frame;
  const end = start + incoming.duration_frames;
  if (copy.clips.some((clip) => clip.transition))
    throw new Error('トランジションのあるトラックでは挿入・上書きできません');
  const result: Clip[] = [];
  for (const clip of copy.clips) {
    const clipEnd = clip.start_frame + clip.duration_frames;
    const affected =
      mode === 'insert' ? clipEnd > start : clip.start_frame < end && clipEnd > start;
    if (!affected) {
      result.push(clip);
      continue;
    }
    if (clip.group_id)
      throw new Error('グループ化されたクリップを含む範囲には挿入・上書きできません');
    if (mode === 'insert') {
      if (clip.start_frame >= start) {
        clip.start_frame += incoming.duration_frames;
        result.push(clip);
      } else {
        const [left, right] = splitClip(clip, start);
        right.start_frame += incoming.duration_frames;
        result.push(left, right);
        origins[clip.id] = [left.id, right.id];
      }
    } else {
      let remainder = clip;
      const retained: string[] = [];
      if (clip.start_frame < start) {
        const [left, right] = splitClip(remainder, start);
        result.push(left);
        retained.push(left.id);
        remainder = right;
      }
      if (remainder.start_frame + remainder.duration_frames > end) {
        const [, right] = splitClip(remainder, end);
        result.push(right);
        retained.push(right.id);
      }
      origins[clip.id] = retained;
    }
  }
  result.push(incoming);
  copy.clips = result;
  return copy;
}

/** 選択クリップをトラック間で移し、グループの相対位置を維持する。 */
export function moveClipsAcrossTracks(
  tracks: Track[],
  selectedIds: string[],
  offset: number
): Track[] {
  const copy = JSON.parse(JSON.stringify(tracks)) as Track[];
  const selected = new Set(selectedIds);
  const moves = copy.flatMap((track, index) =>
    track.clips
      .filter((clip) => selected.has(clip.id))
      .map((clip) => ({ clip, from: index, to: index + offset }))
  );
  if (!moves.length || !offset) return copy;
  for (const move of moves) {
    const from = copy[move.from];
    const to = copy[move.to];
    if (!to || from.locked || to.locked)
      throw new Error('移動先のトラックを確認し、ロックを解除してください');
    if (from.kind !== to.kind) throw new Error('同じ種類のトラックに移動してください');
    if (from.clips.some((clip) => clip.transition) || to.clips.some((clip) => clip.transition))
      throw new Error('トランジションのあるトラックでは移動できません');
  }
  for (const track of copy) track.clips = track.clips.filter((clip) => !selected.has(clip.id));
  for (const move of moves) copy[move.to].clips.push(move.clip);
  for (const track of copy) {
    const clips = [...track.clips].sort((a, b) => a.start_frame - b.start_frame);
    if (
      clips.some(
        (clip, index) =>
          index > 0 &&
          clips[index - 1].start_frame + clips[index - 1].duration_frames > clip.start_frame &&
          (selected.has(clip.id) || selected.has(clips[index - 1].id))
      )
    )
      throw new Error('移動先に重なるクリップがあります');
  }
  return copy;
}

/** 選択クリップの先頭・末尾を、近くの候補に吸着させる。 */
export function snapMoveDelta(
  delta: number,
  clips: { start: number; end: number }[],
  targets: number[],
  threshold: number
): number {
  let result = delta;
  let closest = threshold + 1;
  for (const clip of clips)
    for (const edge of [clip.start, clip.end])
      for (const target of targets) {
        const adjustment = target - (edge + delta);
        if (
          Math.abs(adjustment) <= threshold &&
          Math.abs(adjustment) < closest &&
          clips.every((item) => item.start + delta + adjustment >= 0)
        ) {
          closest = Math.abs(adjustment);
          result = delta + adjustment;
        }
      }
  return result;
}

/** 選択範囲を全トラックの末尾へまとめて複製する。 */
export function duplicateClips(
  timeline: Timeline,
  selectedIds: string[]
): { timeline: Timeline; ids: string[] } {
  const copy = JSON.parse(JSON.stringify(timeline)) as Timeline;
  const selected = new Set(selectedIds);
  const original = copy.tracks.flatMap((track) =>
    track.clips.filter((clip) => selected.has(clip.id)).map((clip) => ({ track, clip }))
  );
  if (!original.length) throw new Error('複製するクリップを選択してください');
  if (original.some(({ track, clip }) => track.locked || clip.transition))
    throw new Error('ロック中またはトランジション付きのクリップは複製できません');
  const start = Math.min(...original.map(({ clip }) => clip.start_frame));
  const end = Math.max(0, ...copy.tracks.map(trackEnd));
  const offset = end - start;
  const groups = new Map<string, string>();
  const ids = new Map<string, string>();
  for (const { track, clip } of original) {
    const clone = JSON.parse(JSON.stringify(clip)) as Clip;
    clone.id = id();
    ids.set(clip.id, clone.id);
    clone.start_frame += offset;
    if (clone.group_id) {
      if (!groups.has(clone.group_id)) groups.set(clone.group_id, id());
      clone.group_id = groups.get(clone.group_id) ?? null;
    }
    track.clips.push(clone);
  }
  for (const caption of [...copy.captions]) {
    const newClipId = caption.clip_id ? ids.get(caption.clip_id) : undefined;
    if (newClipId)
      copy.captions.push({
        ...caption,
        id: id(),
        clip_id: newClipId,
        start_frame: caption.start_frame + offset,
        end_frame: caption.end_frame + offset,
      });
  }
  return { timeline: copy, ids: [...ids.values()] };
}

/** 素材の参照位置を保ちながら、両端をフレーム単位でトリムする。 */
export function trimClip(
  clip: Clip,
  edge: 'start' | 'end',
  frame: number,
  sourceFrames?: number
): Clip {
  if (clip.group_id || clip.transition || clip.speed_segments.length || clip.keyframes.length)
    throw new Error(
      'グループ・速度区間・キーフレーム・トランジションを解除してから端を調整してください'
    );
  const copy = structuredClone(clip);
  const end = clip.start_frame + clip.duration_frames;
  if (edge === 'start') {
    copy.start_frame = Math.max(0, Math.min(end - 1, Math.round(frame)));
    const source = clip.source_frame + (copy.start_frame - clip.start_frame) * clip.speed;
    if (clip.kind === 'video' || clip.kind === 'audio') {
      if (source < 0 || !Number.isInteger(source)) return clip;
      copy.source_frame = source;
    }
    copy.duration_frames = end - copy.start_frame;
  } else copy.duration_frames = Math.max(1, Math.round(frame) - clip.start_frame);
  if (clip.kind === 'video' || clip.kind === 'audio') {
    const sourceEnd = copy.source_frame + copy.duration_frames * copy.speed;
    if (
      Math.min(copy.source_frame, sourceEnd) < 0 ||
      (sourceFrames !== undefined && Math.max(copy.source_frame, sourceEnd) > sourceFrames)
    )
      return clip;
  }
  copy.fade_in_frames = Math.min(copy.fade_in_frames, copy.duration_frames);
  copy.fade_out_frames = Math.min(copy.fade_out_frames, copy.duration_frames);
  return copy;
}
