/** 自動録画後の編集設定。専用 API の保存形式を保持する。 */
export type EditSlot = 'opening' | 'between_battles' | 'ending';
export interface SequenceItem {
  visual_asset_id: string | null;
  audio_asset_id: string | null;
  duration_seconds: number | null;
  visual_volume: number;
  audio_volume: number;
  transition: 'dissolve' | 'fade' | 'wipe_left' | 'wipe_right' | null;
  transition_seconds: number;
}
export type CompositionSettings = Record<EditSlot, SequenceItem[]> & {
  autosave: boolean;
  death_mode: 'keep' | 'cut' | 'speed';
  death_speed: number;
};

/** 折りたたみや別区間に隠れた入力も、保存前に検査する。 */
export function validateComposition(settings: CompositionSettings): string | null {
  const inRange = (value: number, min: number, max: number): boolean =>
    Number.isFinite(value) && value >= min && value <= max;
  for (const [slot, label] of [
    ['opening', 'オープニング'],
    ['between_battles', 'バトルの間'],
    ['ending', 'エンディング'],
  ] as const) {
    for (const [index, item] of settings[slot].entries()) {
      const prefix = `${label}の素材 ${index + 1}`;
      if (item.duration_seconds !== null && !inRange(item.duration_seconds, 0.05, 3600))
        return `${prefix}の長さは 0.05〜3600 秒で入力してください。`;
      if (!inRange(item.visual_volume, 0, 4) || !inRange(item.audio_volume, 0, 4))
        return `${prefix}の音量は 0〜4 倍で入力してください。`;
      if (item.transition && !inRange(item.transition_seconds, 0.05, 10))
        return `${prefix}のトランジションの長さは 0.05〜10 秒で入力してください。`;
    }
  }
  if (settings.death_mode === 'speed' && !inRange(settings.death_speed, 1.1, 32))
    return 'デス区間の速度は 1.1〜32 倍で入力してください。';
  return null;
}
