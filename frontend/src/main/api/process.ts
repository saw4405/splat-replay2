import { JSON_HEADERS, safeReadText } from './utils.ts';
import type { ProcessModeResponse } from './types.ts';

export const processApi = {
  getMode: async (): Promise<ProcessModeResponse> => {
    const response = await fetch('/api/process/mode', { cache: 'no-store' });
    if (!response.ok) {
      throw new Error('動作モードを読み込めませんでした');
    }
    const mode: Partial<ProcessModeResponse> | null = await response.json();
    if (typeof mode?.manual_editing !== 'boolean' || typeof mode.mode_locked !== 'boolean') {
      throw new Error('動作モードの取得結果を確認できませんでした');
    }
    return { manual_editing: mode.manual_editing, mode_locked: mode.mode_locked };
  },
  start: async (): Promise<void> => {
    const response = await fetch('/api/process/start', {
      method: 'POST',
      headers: JSON_HEADERS,
    });
    if (!response.ok) {
      const detail = await safeReadText(response);
      throw new Error(detail || '自動処理の開始に失敗しました');
    }
  },
  startSleep: async (): Promise<void> => {
    const response = await fetch('/api/process/sleep/start', {
      method: 'POST',
      headers: JSON_HEADERS,
    });
    if (!response.ok) {
      const detail = await safeReadText(response);
      throw new Error(detail || '自動スリープの開始に失敗しました');
    }
  },
  cancelSleep: async (): Promise<void> => {
    const response = await fetch('/api/process/sleep', {
      method: 'DELETE',
      headers: JSON_HEADERS,
    });
    if (!response.ok) {
      const detail = await safeReadText(response);
      throw new Error(detail || '自動スリープのキャンセルに失敗しました');
    }
  },
};
