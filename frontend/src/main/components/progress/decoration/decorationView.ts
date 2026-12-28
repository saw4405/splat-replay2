/** 演出の状況を、画面に出す言葉と数に直す。 */

import {
  decorationFrameUrl,
  type DecorationMatch,
  type DecorationStatus,
} from '../../../api/decoration';

/** 今の試合。どれにも取りかかっていなければ、最後に終えた試合。 */
export function focusedMatch(status: DecorationStatus): number {
  if (status.current !== null) return status.current;
  const done = status.matches.map((match) => match.status).lastIndexOf('done');
  return Math.max(0, done);
}

export function drawPercent(match: DecorationMatch): number {
  if (match.phase === 'finishing' || match.status === 'done') return 100;
  if (match.phase !== 'drawing' || match.total <= 0) return 0;
  return Math.round((match.done / match.total) * 100);
}

export function stageLabel(status: DecorationStatus): string {
  if (status.paused) return '録画中のため、演出を一時停止しています';
  if (status.stage === 'thumbnail') return 'サムネイルを作っています';
  if (status.stage === 'aligning') return '演出なしの試合の形式をそろえています';
  const match = status.matches[focusedMatch(status)];
  if (!match) return '';
  if (match.phase === 'finishing') return '音と合わせて仕上げています';
  if (match.phase === 'drawing') return `演出を描いています ${drawPercent(match)}%`;
  if (match.total > 0 && match.done < match.total) {
    return `録画を読み取っています ${match.done} / ${match.total}区間`;
  }
  return match.total > 0 ? '演出の内容を決めています' : '録画を読み取っています';
}

/** その時刻にいちばん近い、演出入りのコマ。無ければ null。 */
export function decoratedFrameUrl(
  status: DecorationStatus,
  videoId: string,
  seconds: number
): string | null {
  const index = status.matches.findIndex((match) => match.video_id === videoId);
  const ready = status.matches[index]?.frames.filter((frame) => frame.ready) ?? [];
  if (ready.length === 0) return null;
  const nearest = ready.reduce((a, b) =>
    Math.abs(b.seconds - seconds) < Math.abs(a.seconds - seconds) ? b : a
  );
  return decorationFrameUrl(status.token, index, 'decorated', nearest.number);
}

/** 一覧が長いときに見せる、今の試合とその前後の先頭位置。 */
export function windowStart(current: number, length: number, size: number): number {
  return Math.max(0, Math.min(current - 1, length - size));
}
