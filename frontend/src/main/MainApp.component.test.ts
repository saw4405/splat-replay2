import { cleanup, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { DomainEvent } from './domainEvents';

const { subscribe, notify } = vi.hoisted(() => ({
  subscribe: vi.fn(),
  notify: vi.fn(),
}));

vi.mock('./api/process', () => ({
  processApi: { getMode: vi.fn(async () => ({ manual_editing: false, mode_locked: false })) },
}));
vi.mock('./domainEvents', () => ({ subscribeDomainEvents: subscribe }));
vi.mock('./notification', () => ({
  notifyRecordingStarted: vi.fn(),
  notifyRecordingStopped: vi.fn(),
  showNotificationAlways: notify,
}));
vi.mock(
  './components/settings/SettingsDialog.svelte',
  () => import('../test-utils/NotificationDialogStub.svelte')
);
vi.mock(
  './components/recording/VideoPreviewContainer.svelte',
  () => import('../test-utils/NotificationDialogStub.svelte')
);
vi.mock(
  './components/recording/BottomDrawer.svelte',
  () => import('../test-utils/NotificationDialogStub.svelte')
);
vi.mock(
  './components/imported/ImportedVideoEntry.svelte',
  () => import('../test-utils/NotificationDialogStub.svelte')
);

import MainApp from './MainApp.svelte';

describe('録画開始の通知', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it.each([
    ['failed', '録画を開始できませんでした。この試合は録画されていません。'],
    ['unknown', '録画状態を確認できませんでした。'],
  ])('%s を区別して画面と通知に表示する', async (status, message) => {
    let handler: ((event: DomainEvent) => void) | undefined;
    subscribe.mockImplementation((callback: (event: DomainEvent) => void) => {
      handler = callback;
      return { close: vi.fn() };
    });
    render(MainApp);
    handler?.({ type: 'domain.recording.start_problem', payload: { status } });
    await waitFor(() => expect(screen.getByText(new RegExp(message))).toBeTruthy());
    expect(notify).toHaveBeenCalledWith('録画の開始を確認', expect.stringContaining(message));
  });
});
