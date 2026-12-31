/* Attachment blob loading: authenticated fetch -> cached object URLs for inline images/files. */

import { useEffect, useState } from 'react';
import { api } from './api';

interface CacheEntry {
  promise: Promise<string>;
  url?: string;
  error?: string;
}

const cache = new Map<string, CacheEntry>();

function attachmentUrl(id: string): Promise<string> {
  const existing = cache.get(id);
  if (existing) return existing.promise;
  const entry: CacheEntry = {
    promise: api.attachmentBlob(id).then((blob) => {
      const url = URL.createObjectURL(blob);
      entry.url = url;
      return url;
    }),
  };
  cache.set(id, entry);
  entry.promise.catch(() => {
    // allow a retry on the next render/interaction
    if (cache.get(id) === entry) cache.delete(id);
  });
  return entry.promise;
}

export function useAttachmentUrl(id?: string | null): { url: string | null; error: boolean } {
  const [state, setState] = useState<{ url: string | null; error: boolean }>(() => {
    if (!id) return { url: null, error: false };
    const entry = cache.get(id);
    return entry?.url ? { url: entry.url, error: false } : { url: null, error: false };
  });
  useEffect(() => {
    if (!id) {
      setState({ url: null, error: false });
      return;
    }
    const entry = cache.get(id);
    if (entry?.url) {
      setState({ url: entry.url, error: false });
      return;
    }
    let cancelled = false;
    setState({ url: null, error: false });
    attachmentUrl(id)
      .then((url) => { if (!cancelled) setState({ url, error: false }); })
      .catch(() => { if (!cancelled) setState({ url: null, error: true }); });
    return () => { cancelled = true; };
  }, [id]);
  return state;
}

export function formatBytes(size: number): string {
  const n = Number(size) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export async function downloadAttachment(att: { id: string; name: string }): Promise<void> {
  const blob = await api.attachmentBlob(att.id);
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = att.name || 'attachment';
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const SAFE_IMAGE_MIMES = /^image\/(png|jpeg|gif|webp|bmp)$/i;

export async function openAttachment(att: { id: string; name?: string; mime?: string }): Promise<void> {
  if (!SAFE_IMAGE_MIMES.test(att.mime || '')) {
    await downloadAttachment({ id: att.id, name: att.name || 'attachment' });
    return;
  }
  const url = await attachmentUrl(att.id);
  window.open(url, '_blank', 'noopener,noreferrer');
}
