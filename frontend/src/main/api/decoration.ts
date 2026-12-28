/** 演出を付けている途中の状況。バックエンドは snake_case で返す。 */

export interface DecorationFrame {
  number: number;
  seconds: number;
  ready: boolean;
}

export interface DecorationCard {
  kind: string;
  label: string;
  count: number;
  frame: number;
}

export interface DecorationMatch {
  video_id: string;
  status: 'pending' | 'active' | 'done' | 'failed';
  phase: 'reading' | 'drawing' | 'finishing';
  done: number;
  total: number;
  frames: DecorationFrame[];
  cards: DecorationCard[];
}

export interface DecorationStatus {
  active: true;
  token: string;
  stage: 'matches' | 'aligning' | 'thumbnail';
  current: number | null;
  paused: boolean;
  thumbnail_steps: number;
  matches: DecorationMatch[];
}

const BASE = '/api/progress/decoration';

/** 演出をしていないか、読めなければ null。 */
export async function fetchDecorationStatus(signal: AbortSignal): Promise<DecorationStatus | null> {
  try {
    const response = await fetch(BASE, { signal });
    if (!response.ok) return null;
    const data = (await response.json()) as Partial<DecorationStatus> | null;
    return data?.active === true && Array.isArray(data.matches) ? (data as DecorationStatus) : null;
  } catch {
    return null;
  }
}

export function decorationFrameUrl(
  token: string,
  matchIndex: number,
  variant: 'raw' | 'decorated',
  frame: number
): string {
  return `${BASE}/${token}/matches/${matchIndex}/${variant}/${frame}`;
}

export function thumbnailStepUrl(token: string, step: number): string {
  return `${BASE}/${token}/thumbnail/${step}`;
}
