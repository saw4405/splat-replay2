<script lang="ts">
  import { onDestroy } from 'svelte';
  import BaseDialog from '../../../common/components/BaseDialog.svelte';
  import {
    fetchLegalDocument,
    fetchLegalDocuments,
    type LegalDocumentItem,
  } from '../../api/legalDocuments';

  interface Props {
    open?: boolean;
  }

  let { open = $bindable(false) }: Props = $props();
  let documents = $state<LegalDocumentItem[]>([]);
  let selectedId = $state('');
  let documentText = $state('');
  let listLoading = $state(false);
  let documentLoading = $state(false);
  let errorMessage = $state('');
  let requestController: AbortController | null = null;
  let documentController: AbortController | null = null;
  let documentRequestId = 0;

  $effect(() => {
    if (!open) {
      requestController?.abort();
      documentController?.abort();
      return;
    }

    const controller = new AbortController();
    requestController = controller;
    void loadDocuments(controller.signal);
    return () => controller.abort();
  });

  onDestroy(() => {
    requestController?.abort();
    documentController?.abort();
  });

  async function loadDocuments(signal: AbortSignal): Promise<void> {
    listLoading = true;
    errorMessage = '';
    documents = [];
    selectedId = '';
    documentText = '';
    try {
      const loadedDocuments = await fetchLegalDocuments(signal);
      if (signal.aborted) return;
      documents = loadedDocuments;
      const initialDocument =
        documents.find((document) => document.id === 'NOTICE_INDEX.md') ?? documents[0];
      if (initialDocument) {
        selectedId = initialDocument.id;
        void loadDocument(initialDocument.id);
      }
    } catch (error: unknown) {
      if (!signal.aborted) {
        errorMessage = error instanceof Error ? error.message : '通知文書を読み込めませんでした。';
      }
    } finally {
      if (!signal.aborted) listLoading = false;
    }
  }

  async function loadDocument(documentId: string): Promise<void> {
    documentController?.abort();
    const controller = new AbortController();
    documentController = controller;
    const requestId = ++documentRequestId;
    selectedId = documentId;
    documentText = '';
    documentLoading = true;
    errorMessage = '';
    try {
      const loadedText = await fetchLegalDocument(documentId, controller.signal);
      if (controller.signal.aborted || requestId !== documentRequestId) return;
      documentText = loadedText;
    } catch (error: unknown) {
      if (!controller.signal.aborted && requestId === documentRequestId) {
        errorMessage = error instanceof Error ? error.message : '通知文書を読み込めませんでした。';
      }
    } finally {
      if (!controller.signal.aborted && requestId === documentRequestId) {
        documentLoading = false;
      }
    }
  }
</script>

<BaseDialog
  bind:open
  title="利用条件・第三者通知"
  titleId="legal-documents-dialog-title"
  showFooter={false}
  showCloseButton={true}
  allowBackdropClose={true}
  maxWidth="64rem"
  maxHeight="88vh"
  mobileFullscreen={true}
>
  <div class="legal-viewer">
    <p class="legal-notice">
      収録対象の確認は未完了です。この一覧は第三者通知の完全な網羅や配布条件の適合を示すものではありません。
    </p>

    {#if errorMessage}
      <p class="legal-error" role="alert">{errorMessage}</p>
    {/if}

    {#if listLoading}
      <p role="status">文書一覧を読み込み中です...</p>
    {:else if documents.length === 0 && !errorMessage}
      <p class="legal-empty">表示できる文書がありません。</p>
    {:else}
      <div class="legal-content">
        <nav class="legal-list" aria-label="通知文書一覧">
          {#each documents as document (document.id)}
            <button
              class:selected={selectedId === document.id}
              type="button"
              aria-pressed={selectedId === document.id}
              onclick={() => void loadDocument(document.id)}
              data-testid={`legal-document-${document.id}`}
            >
              {document.id}
            </button>
          {/each}
        </nav>
        <section class="legal-reading" aria-label="選択した文書">
          {#if documentLoading}
            <p role="status">本文を読み込み中です...</p>
          {:else if selectedId}
            <pre data-testid="legal-document-body">{documentText}</pre>
          {/if}
        </section>
      </div>
    {/if}
  </div>
</BaseDialog>

<style>
  .legal-viewer {
    display: flex;
    flex-direction: column;
    gap: 1rem;
    min-height: 0;
    height: 100%;
  }

  .legal-notice {
    margin: 0;
    color: rgba(var(--theme-rgb-warning), 0.95);
    line-height: 1.5;
  }

  .legal-error {
    margin: 0;
    color: rgba(var(--theme-rgb-danger), 0.95);
  }

  .legal-empty {
    margin: 0;
    color: rgba(var(--theme-rgb-light-slate), 0.78);
  }

  .legal-content {
    display: grid;
    grid-template-columns: minmax(13rem, 0.85fr) minmax(0, 2fr);
    gap: 1rem;
    min-height: 0;
    flex: 1;
  }

  .legal-list,
  .legal-reading {
    min-height: 0;
    overflow: auto;
    border: 1px solid rgba(var(--theme-rgb-white), 0.12);
    border-radius: 0.75rem;
    background: rgba(var(--theme-rgb-black), 0.16);
  }

  .legal-list {
    display: flex;
    flex-direction: column;
    padding: 0.4rem;
  }

  .legal-list button {
    border: 0;
    border-radius: 0.5rem;
    padding: 0.65rem 0.75rem;
    background: transparent;
    color: rgba(var(--theme-rgb-light-slate), 0.9);
    text-align: left;
    overflow-wrap: anywhere;
    cursor: pointer;
  }

  .legal-list button:hover,
  .legal-list button.selected {
    background: rgba(var(--theme-rgb-accent), 0.2);
    color: rgba(var(--theme-rgb-white), 0.98);
  }

  .legal-list button:focus-visible {
    outline: 2px solid var(--theme-accent-color);
    outline-offset: -2px;
  }

  .legal-reading {
    padding: 1rem;
  }

  .legal-reading pre {
    margin: 0;
    color: rgba(var(--theme-rgb-light-slate), 0.92);
    font: inherit;
    line-height: 1.5;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    user-select: text;
  }

  @media (max-width: 44rem) {
    .legal-content {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: minmax(8rem, 0.7fr) minmax(0, 2fr);
    }
  }
</style>
