/**
 * LegalDocumentsDialog component behavior.
 *
 * 分類: component
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';
import LegalDocumentsDialog from './LegalDocumentsDialog.svelte';

describe('LegalDocumentsDialog.svelte', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('文書を一覧から選び、本文を原文のまま表示する', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, options?: RequestInit) => {
      const url = String(input);
      if (url === '/api/legal/documents') {
        return {
          ok: true,
          json: async () => [
            { id: 'NOTICE_INDEX.md', name: 'NOTICE_INDEX.md' },
            { id: 'LICENSE', name: 'LICENSE' },
          ],
        } as Response;
      }
      if (url.includes('document_id=NOTICE_INDEX.md')) {
        return { ok: true, text: async () => '[LICENSE](LICENSE)' } as Response;
      }
      return { ok: true, text: async () => 'Own license original text' } as Response;
    });
    vi.stubGlobal('fetch', fetchMock);

    render(LegalDocumentsDialog, { props: { open: true } });

    const dialog = await screen.findByRole('dialog', { name: '利用条件・第三者通知' });
    await waitFor(() => {
      expect(within(dialog).getByTestId('legal-document-body')).toHaveTextContent(
        '[LICENSE](LICENSE)'
      );
    });
    await user.click(within(dialog).getByRole('button', { name: 'LICENSE', exact: true }));

    expect(await within(dialog).findByTestId('legal-document-body')).toHaveTextContent(
      'Own license original text'
    );
    expect(fetchMock.mock.calls.every(([, options]) => options?.cache === 'no-store')).toBe(true);
  });
});
