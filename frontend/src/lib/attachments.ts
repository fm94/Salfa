/* Attachment blob loading: authenticated fetch -> small LRU cache of object URLs for inline
   images/files. Entries are reference-counted while a component displays them; when entries
   exceed the budget and nobody is showing them, their object URLs are revoked. */

import { useEffect, useState } from 'react';
import { api } from './api';

interface CacheEntry {
  promise: Promise<string>;
  url?: string;
  bytes: number;
  refs: number;
}

const MAX_ENTRIES = 32;
const MAX_TOTAL_BYTES = 24 * 1024 * 1024;
const cache = new Map<string, CacheEntry>();
let totalBytes = 0;

function touch(id: string, entry: CacheEntry): void {
  // Map iteration order is the LRU order: re-insert on use.
  cache.delete(id);
  cache.set(id, entry);
}

function pruneCache(): void {
  if (cache.size <= MAX_ENTRIES && totalBytes <= MAX_TOTAL_BYTES) return;
  for (const [id, entry] of Array.from(cache.entries())) {
    if (cache.size <= MAX_ENTRIES && totalBytes <= MAX_TOTAL_BYTES) break;
    if (entry.refs > 0 || !entry.url) continue;
    URL.revokeObjectURL(entry.url);
    totalBytes -= entry.bytes;
    cache.delete(id);
  }
}

function acquire(id: string): CacheEntry {
  const existing = cache.get(id);
  if (existing) {
    touch(id, existing);
    existing.refs += 1;
    return existing;
  }
  const entry: CacheEntry = { promise: Promise.resolve(''), bytes: 0, refs: 1 };
  entry.promise = api.attachmentBlob(id).then((blob) => {
    const url = URL.createObjectURL(blob);
    if (cache.get(id) !== entry) {
      // Removed while loading: never leak an orphaned object URL.
      URL.revokeObjectURL(url);
      return url;
    }
    entry.url = url;
    entry.bytes = blob.size || 0;
    totalBytes += entry.bytes;
    pruneCache();
    return url;
  });
  cache.set(id, entry);
  entry.promise.catch(() => {
    // allow a retry on the next render/interaction
    if (cache.get(id) === entry) {
      if (entry.url) {
        URL.revokeObjectURL(entry.url);
        totalBytes -= entry.bytes;
      }
      cache.delete(id);
    }
  });
  return entry;
}

function release(entry: CacheEntry | null): void {
  if (!entry) return;
  entry.refs = Math.max(0, entry.refs - 1);
  pruneCache();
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
    const entry = acquire(id);
    let cancelled = false;
    if (entry.url) {
      setState({ url: entry.url, error: false });
    } else {
      setState({ url: null, error: false });
      entry.promise
        .then((url) => { if (!cancelled) setState({ url, error: false }); })
        .catch(() => { if (!cancelled) setState({ url: null, error: true }); });
    }
    return () => {
      cancelled = true;
      release(entry);
    };
  }, [id]);
  return state;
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
  // Ephemeral URL for the popped-out viewer (the inline <img> keeps using the bounded cache).
  const blob = await api.attachmentBlob(att.id);
  const url = URL.createObjectURL(blob);
  window.open(url, '_blank', 'noopener,noreferrer');
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
