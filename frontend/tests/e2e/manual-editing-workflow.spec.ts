import { existsSync } from 'node:fs';
import { basename } from 'node:path';

import { expect, test } from '@playwright/test';

import {
  environment,
  gotoMain,
  prepareRecordedSeedAssets,
  recordableReplayAssets,
} from './support/appHelpers';

test.use({ actionTimeout: 15_000 });

test('手動編集を再開し、確認した元録画だけを削除して次の編集を始める', async ({ page }) => {
  const replay = environment();
  const [asset] = recordableReplayAssets(replay);
  if (!asset) throw new Error('手動編集の録画fixtureが見つかりません。');
  const [first, second] = prepareRecordedSeedAssets(replay, [
    { asset, fileStem: 'manual-edit-first' },
    { asset, fileStem: 'manual-edit-second' },
  ]);

  await gotoMain(page);
  await expect(page.getByRole('button', { name: '自動処理', exact: true })).toBeVisible();
  await page.getByTestId('settings-button').click();
  const settings = page.getByRole('dialog', { name: '設定' });
  await settings.getByRole('radio', { name: 'すべての設定' }).click();
  await settings.getByTestId('settings-section-behavior').click();
  await settings.getByText('手動で編集する', { exact: true }).click();
  await expect(settings.getByRole('checkbox', { name: '手動で編集する' })).toBeChecked();
  await settings.getByRole('button', { name: '保存', exact: true }).click();
  await expect(settings).toBeHidden();

  const editButton = page.getByRole('button', { name: '編集開始', exact: true });
  const editor = page.getByRole('dialog', { name: '動画編集' });
  const firstChoice = editor.getByRole('checkbox', { name: /manual-edit-first/ });
  const secondChoice = editor.getByRole('checkbox', { name: /manual-edit-second/ });
  await editButton.click();
  await expect(firstChoice).toBeVisible();
  await expect(firstChoice).not.toBeChecked();
  await expect(secondChoice).not.toBeChecked();

  await firstChoice.click();
  await expect(firstChoice).toBeChecked();
  await expect(editor.getByRole('button', { name: '書き出し', exact: true })).toBeEnabled();
  await editor.getByRole('textbox', { name: '編集タイトル' }).fill('再開する編集');
  await expect(editor.getByText('自動保存済み', { exact: true })).toBeVisible();

  await gotoMain(page);
  await editButton.click();
  await expect(firstChoice).toBeChecked();
  await expect(secondChoice).not.toBeChecked();
  await expect(editor.getByRole('textbox', { name: '編集タイトル' })).toHaveValue('再開する編集');

  await editor.getByRole('button', { name: `${basename(first.videoPath)}の元録画を削除` }).click();
  const confirmation = page.getByRole('dialog', { name: '確認' });
  await confirmation.getByRole('button', { name: '元録画を削除', exact: true }).click();
  await expect(firstChoice).toHaveCount(0);
  await expect(secondChoice).toBeVisible();
  expect(existsSync(first.videoPath)).toBe(false);
  expect(existsSync(first.metadataPath)).toBe(false);
  expect(existsSync(second.videoPath)).toBe(true);

  await secondChoice.click();
  await expect(secondChoice).toBeChecked();
  await expect(editor.getByText('自動保存済み', { exact: true })).toBeVisible();
  await editor.getByRole('button', { name: '新しい編集', exact: true }).click();
  await confirmation.getByRole('button', { name: '新しい編集を始める', exact: true }).click();
  await expect(secondChoice).not.toBeChecked();
  await expect(editor.getByRole('button', { name: '書き出し', exact: true })).toBeDisabled();
  expect(existsSync(second.videoPath)).toBe(true);

  await editor.getByRole('button', { name: '閉じる', exact: true }).click();
  await page.getByTestId('settings-button').click();
  await settings.getByRole('radio', { name: 'すべての設定' }).click();
  await settings.getByTestId('settings-section-behavior').click();
  await settings.getByText('手動で編集する', { exact: true }).click();
  await settings.getByRole('button', { name: '保存', exact: true }).click();
  await expect(settings).toBeHidden();
  await expect(page.getByRole('button', { name: '自動処理', exact: true })).toBeDisabled();
});
