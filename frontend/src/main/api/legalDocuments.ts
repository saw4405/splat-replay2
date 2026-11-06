export interface LegalDocumentItem {
  id: string;
  name: string;
}

export async function fetchLegalDocuments(signal?: AbortSignal): Promise<LegalDocumentItem[]> {
  const response = await fetch('/api/legal/documents', { cache: 'no-store', signal });
  if (!response.ok) {
    throw new Error('通知文書一覧を読み込めませんでした。');
  }
  return (await response.json()) as LegalDocumentItem[];
}

export async function fetchLegalDocument(
  documentId: string,
  signal?: AbortSignal
): Promise<string> {
  const query = new URLSearchParams({ document_id: documentId });
  const response = await fetch(`/api/legal/document?${query.toString()}`, {
    cache: 'no-store',
    signal,
  });
  if (!response.ok) {
    throw new Error('通知文書を読み込めませんでした。');
  }
  return response.text();
}
