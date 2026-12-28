import type { Caption, Clip, Timeline } from '../api/editingProjects';

type Segment = { start: number; end: number; source: number; speed: number };
type Range = { start: number; end: number; point?: boolean };

function segments(clip: Clip): Segment[] | null {
  if (
    !Number.isInteger(clip.start_frame) ||
    clip.start_frame < 0 ||
    !Number.isInteger(clip.source_frame) ||
    clip.source_frame < 0 ||
    !Number.isInteger(clip.duration_frames) ||
    clip.duration_frames <= 0
  )
    return null;
  const speeds = clip.speed_segments.length
    ? clip.speed_segments
    : [{ duration_frames: clip.duration_frames, speed: clip.speed }];
  if (
    speeds.some(
      (part) =>
        !Number.isInteger(part.duration_frames) ||
        part.duration_frames <= 0 ||
        !Number.isFinite(part.speed) ||
        (part.speed !== 0 && Math.abs(part.speed) < 0.05)
    ) ||
    speeds.reduce((sum, part) => sum + part.duration_frames, 0) !== clip.duration_frames
  )
    return null;
  let frame = 0;
  let source = clip.source_frame;
  return speeds.map((part) => {
    const segment = { start: frame, end: frame + part.duration_frames, source, speed: part.speed };
    frame = segment.end;
    source += part.duration_frames * part.speed;
    return segment;
  });
}
export function hasValidClipTiming(timeline: Timeline): boolean {
  return timeline.tracks.every((track) => track.clips.every((clip) => segments(clip) !== null));
}
function sourceRanges(clip: Clip, caption: Caption): Range[] | null {
  const parts = segments(clip);
  if (!parts) return null;
  const start = caption.start_frame - clip.start_frame;
  const end = caption.end_frame - clip.start_frame;
  return parts.flatMap((part) => {
    const left = Math.max(start, part.start);
    const right = Math.min(end, part.end);
    if (left >= right) return [];
    const first = part.source + (left - part.start) * part.speed;
    const last = part.source + (right - part.start) * part.speed;
    return [{ start: Math.min(first, last), end: Math.max(first, last), point: part.speed === 0 }];
  });
}
function outputRanges(clip: Clip, source: Range[]): Range[] | null {
  const parts = segments(clip);
  if (!parts) return null;
  const result: Range[] = [];
  for (const part of parts)
    for (const range of source) {
      if (part.speed === 0) {
        if (
          (range.point && part.source === range.start) ||
          (!range.point && part.source >= range.start && part.source < range.end)
        )
          result.push({ start: part.start, end: part.end });
        continue;
      }
      const sourceEnd = part.source + (part.end - part.start) * part.speed;
      const low = Math.min(part.source, sourceEnd);
      const high = Math.max(part.source, sourceEnd);
      if (range.point) {
        if (range.start < low || range.start >= high) continue;
        const position = part.start + (range.start - part.source) / part.speed;
        result.push({ start: position, end: Math.min(part.end, position + 1) });
        continue;
      }
      const left = Math.max(low, range.start);
      const right = Math.min(high, range.end);
      if (left >= right) continue;
      const a = part.start + (left - part.source) / part.speed;
      const b = part.start + (right - part.source) / part.speed;
      result.push({ start: Math.min(a, b), end: Math.max(a, b) });
    }
  return result
    .sort((a, b) => a.start - b.start)
    .reduce<Range[]>((merged, item) => {
      const last = merged[merged.length - 1];
      if (last && item.start <= last.end + 1e-6) last.end = Math.max(last.end, item.end);
      else merged.push({ ...item });
      return merged;
    }, []);
}
const timing = (clip: Clip): string =>
  JSON.stringify([
    clip.start_frame,
    clip.duration_frames,
    clip.source_frame,
    clip.speed,
    clip.speed_segments,
    clip.asset_id,
  ]);

/** 前回と現在を比べ、録画クリップに紐づく字幕だけを素材時間に沿って移す。 */
export function syncLinkedCaptions(
  previous: Timeline,
  current: Timeline,
  origins: Record<string, string[]> = {}
): Caption[] {
  const beforeClips = new Map(
    previous.tracks.flatMap((track) => track.clips).map((clip) => [clip.id, clip])
  );
  const afterClips = new Map(
    current.tracks.flatMap((track) => track.clips).map((clip) => [clip.id, clip])
  );
  const beforeCaptions = new Map(previous.captions.map((caption) => [caption.id, caption]));
  const used = new Set(current.captions.map((caption) => caption.id));
  return current.captions.flatMap((caption) => {
    if (!caption.clip_id) return [caption];
    const prior = beforeCaptions.get(caption.id);
    const before = beforeClips.get(caption.clip_id);
    if (
      !prior ||
      !before ||
      prior.clip_id !== caption.clip_id ||
      prior.start_frame !== caption.start_frame ||
      prior.end_frame !== caption.end_frame
    )
      return [caption];
    const targets = (origins[before.id] ?? [before.id])
      .map((id) => afterClips.get(id))
      .filter((clip): clip is Clip => Boolean(clip));
    if (
      targets.length === 1 &&
      targets[0].id === before.id &&
      timing(before) === timing(targets[0])
    )
      return [caption];
    const ranges = sourceRanges(before, caption);
    if (!ranges) return [caption];
    const items: Caption[] = [];
    for (const target of targets) {
      if (target.asset_id !== before.asset_id) continue;
      const outputs = outputRanges(target, ranges);
      if (!outputs) return [caption];
      for (const output of outputs) {
        const start = Math.max(target.start_frame, target.start_frame + Math.round(output.start));
        const end = Math.min(
          target.start_frame + target.duration_frames,
          target.start_frame + Math.round(output.end)
        );
        if (end <= start) continue;
        let id = caption.id;
        if (items.length) {
          let suffix = 1;
          id = `${caption.id}-${target.id}-${suffix}`;
          while (used.has(id)) id = `${caption.id}-${target.id}-${++suffix}`;
          used.add(id);
        }
        items.push({ ...caption, id, start_frame: start, end_frame: end, clip_id: target.id });
      }
    }
    return items;
  });
}
