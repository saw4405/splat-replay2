import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import SettingsDialog from './SettingsDialog.svelte';
import type { SettingsResponse } from './types';
import type { CompositionSettings } from './editComposition';

const settings: SettingsResponse = {
  sections: [
    {
      id: 'video_edit',
      label: '動画編集',
      fields: [
        {
          id: 'volume_multiplier',
          label: '音量倍率',
          description: '',
          type: 'float',
          value: 1,
          user_editable: true,
          requirement: 'optional',
          display_level: 'basic',
        },
      ],
    },
  ],
};
let composition: CompositionSettings;
let writes: string[];
let fail: 'composition' | 'general' | 'read' | null;
let parentSaved: unknown;
beforeEach(() => {
  composition = {
    autosave: true,
    opening: [],
    between_battles: [],
    ending: [],
    death_mode: 'keep',
    death_speed: 4,
  };
  writes = [];
  fail = null;
  parentSaved = null;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith('/api/settings')) {
        if (init?.method === 'PUT') {
          writes.push('general');
          if (fail === 'general') return new Response('{}', { status: 500 });
          parentSaved = JSON.parse(String(init.body));
        }
        return Response.json(settings);
      }
      if (url === '/api/edit-projects/settings') {
        if (init?.method === 'PUT') {
          writes.push('composition');
          if (fail === 'composition')
            return Response.json({ detail: '保存エラー' }, { status: 400 });
          composition = JSON.parse(String(init.body)) as CompositionSettings;
        } else if (fail === 'read') return new Response('{}', { status: 500 });
        return Response.json(composition);
      }
      if (url.endsWith('/assets')) return Response.json({ assets: [] });
      if (url.endsWith('/capabilities')) return Response.json({ automatic_death_detection: false });
      return Response.json({});
    })
  );
});
afterEach(() => vi.unstubAllGlobals());
async function openSettings() {
  const user = userEvent.setup();
  render(SettingsDialog, { props: { open: true } });
  await screen.findByRole('spinbutton', { name: /音量倍率/ });
  await user.click(screen.getByRole('radio', { name: 'すべての設定', exact: true }));
  await user.click(screen.getByRole('tab', { name: '編集', exact: true }));
  return user;
}
it('編集タブで直接変更し、共通保存で構成→通常設定の順に保存する', async () => {
  const user = await openSettings();
  await user.click(await screen.findByRole('checkbox', { name: /手動編集の変更を自動保存する/ }));
  await fireEvent.input(screen.getByRole('spinbutton', { name: /音量倍率/ }), {
    target: { value: '1.5' },
  });
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes).toEqual(['composition', 'general']);
  expect(composition.autosave).toBe(false);
  expect(parentSaved).toEqual({
    sections: [{ id: 'video_edit', values: { volume_multiplier: 1.5 } }],
  });
});
it('キャンセルすると両方の下書きを保存しない', async () => {
  const user = await openSettings();
  await user.click(await screen.findByRole('checkbox', { name: /手動編集の変更を自動保存する/ }));
  await fireEvent.input(screen.getByRole('spinbutton', { name: /音量倍率/ }), {
    target: { value: '1.5' },
  });
  await user.click(screen.getByRole('button', { name: 'キャンセル', exact: true }));
  expect(writes).toEqual([]);
  expect(composition.autosave).toBe(true);
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
it('構成保存に失敗したら通常設定を保存せず、入力を保持する', async () => {
  const user = await openSettings();
  fail = 'composition';
  await user.click(await screen.findByRole('checkbox', { name: /手動編集の変更を自動保存する/ }));
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  expect(await screen.findByText(/動画編集の設定を保存できませんでした/)).toBeInTheDocument();
  expect(writes).toEqual(['composition']);
  expect(screen.getByRole('checkbox', { name: /手動編集の変更を自動保存する/ })).not.toBeChecked();
  fail = null;
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  await waitFor(() => expect(writes).toEqual(['composition', 'composition', 'general']));
});
it('構成だけ保存できた場合は明示し、再試行では通常設定だけを保存する', async () => {
  const user = await openSettings();
  fail = 'general';
  await user.click(await screen.findByRole('checkbox', { name: /手動編集の変更を自動保存する/ }));
  await fireEvent.input(screen.getByRole('spinbutton', { name: /音量倍率/ }), {
    target: { value: '1.5' },
  });
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  expect(await screen.findByText(/動画編集の設定は保存済みです/)).toBeInTheDocument();
  expect(screen.getByRole('spinbutton', { name: /音量倍率/ })).toHaveValue(1.5);
  expect(screen.getByRole('button', { name: '未保存の変更を破棄して閉じる' })).toBeInTheDocument();
  fail = null;
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(writes).toEqual(['composition', 'general', 'general']);
});
it('構成の読み込みに失敗しても親入力を消さず、失敗した設定だけを再読込する', async () => {
  fail = 'read';
  const user = await openSettings();
  await fireEvent.input(screen.getByRole('spinbutton', { name: /音量倍率/ }), {
    target: { value: '1.5' },
  });
  expect(screen.getByRole('button', { name: '保存', exact: true })).toBeDisabled();
  fail = null;
  await user.click(screen.getByRole('button', { name: '動画編集の設定を再読み込み' }));
  await screen.findByRole('checkbox', { name: /手動編集の変更を自動保存する/ });
  expect(screen.getByRole('spinbutton', { name: /音量倍率/ })).toHaveValue(1.5);
  expect(screen.getByRole('button', { name: '保存', exact: true })).toBeEnabled();
  expect(writes).toEqual([]);
});

it('別区間に隠れた範囲外の値も保存せず、修正箇所を知らせる', async () => {
  const user = await openSettings();
  await user.click(screen.getByText('動画の構成', { exact: true }));
  await user.click(screen.getByRole('button', { name: '素材を追加', exact: true }));
  await fireEvent.input(screen.getByRole('spinbutton', { name: '長さ（秒）' }), {
    target: { value: '4000' },
  });
  await user.click(screen.getByRole('button', { name: /エンディング/ }));
  await user.click(screen.getByRole('button', { name: '保存', exact: true }));
  expect(
    await screen.findByText('オープニングの素材 1の長さは 0.05〜3600 秒で入力してください。')
  ).toBeInTheDocument();
  expect(writes).toEqual([]);
});

it('折りたたみ内で区間を切り替えても素材の入力を保持し、利用不能な自動加工は選べない', async () => {
  const user = await openSettings();
  await user.click(screen.getByText('動画の構成', { exact: true }));
  await user.click(screen.getByRole('button', { name: '素材を追加', exact: true }));
  await fireEvent.input(screen.getByRole('spinbutton', { name: '長さ（秒）' }), {
    target: { value: '5' },
  });
  await user.click(screen.getByRole('button', { name: /エンディング/ }));
  await user.click(screen.getByRole('button', { name: /オープニング/ }));
  expect(screen.getByRole('spinbutton', { name: '長さ（秒）' })).toHaveValue(5);
  await user.click(screen.getByText('デス区間', { exact: true }));
  expect(screen.getByRole('option', { name: 'カット' })).toBeDisabled();
  expect(screen.getByRole('option', { name: '早送り' })).toBeDisabled();
});
