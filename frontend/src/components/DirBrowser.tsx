/* Server-side directory browser (used for task working directory + review repo picker). */

import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, Check, Folder, FolderOpen, FolderPlus, GitBranch, Loader2, X } from 'lucide-react';
import { api, apiFor, type ApiTarget } from '../lib/api';
import { cls, parseErrorText, shortenPath } from '../lib/format';
import type { BrowseResult } from '../lib/types';
import { Button, InlineError, Input, Modal } from './ui';

export function DirBrowser({ open, onClose, onSelect, initialPath, title = 'Choose a directory', selectLabel = 'Select this folder', target }: {
  open: boolean;
  onClose: () => void;
  onSelect: (path: string) => void;
  initialPath?: string;
  title?: string;
  selectLabel?: string;
  /** Server to browse (defaults to the active one). */
  target?: ApiTarget;
}) {
  const [data, setData] = useState<BrowseResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [pathInput, setPathInput] = useState('');
  const [recent, setRecent] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState('New folder');
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState('');
  const newRef = useRef<HTMLInputElement>(null);
  const loadSeqRef = useRef(0);
  const pathEditedRef = useRef(false);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const client = useMemo(() => (target ? apiFor(target) : api), [target?.baseUrl, target?.token]);

  const load = async (path?: string) => {
    const seq = ++loadSeqRef.current;
    setLoading(true);
    setError('');
    setCreating(false);
    setCreateError('');
    try {
      const res = await client.browse(path);
      if (seq !== loadSeqRef.current) return; // a newer navigation superseded this request
      setData(res);
      // Explicit navigation always syncs the input; the initial load must not clobber a path
      // the user typed while the first request was still in flight.
      if (path !== undefined || !pathEditedRef.current) {
        pathEditedRef.current = false;
        setPathInput(res.path);
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      setError(parseErrorText(err));
    } finally {
      if (seq === loadSeqRef.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    void load(initialPath || undefined);
    client.recentDirs().then((r) => setRecent(r.recent)).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialPath, client]);

  const go = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (pathInput.trim()) void load(pathInput.trim());
  };

  useEffect(() => {
    if (!creating) return;
    const raf = requestAnimationFrame(() => {
      newRef.current?.focus();
      newRef.current?.select();
    });
    return () => cancelAnimationFrame(raf);
  }, [creating]);

  const startCreate = () => {
    if (!data) return;
    setNewName('New folder');
    setCreateError('');
    setCreating(true);
  };

  const cancelCreate = () => {
    setCreating(false);
    setCreateError('');
    setCreateBusy(false);
  };

  const submitCreate = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!data || createBusy) return;
    const name = newName.trim();
    if (!name) {
      setCreateError('Enter a folder name.');
      return;
    }
    if (name === '.' || name === '..' || /[\\/]/.test(name)) {
      setCreateError('Folder name cannot contain slashes.');
      return;
    }
    setCreateBusy(true);
    setCreateError('');
    try {
      const res = await client.mkdirDir(data.path, name);
      setCreating(false);
      await load(res.path);
    } catch (err) {
      setCreateError(parseErrorText(err));
    } finally {
      setCreateBusy(false);
    }
  };

  return (
    <Modal
      open={open} onClose={onClose} title={title} subtitle="Browse folders on the machine that runs the Salfa backend." width={620}
      footer={
        <>
          <div className="grow muted" style={{ fontSize: 12 }} data-testid="dir-current">{data ? shortenPath(data.path, 56) : ''}</div>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" icon={Check} disabled={!data} onClick={() => data && onSelect(data.path)} data-testid="dir-select">{selectLabel}</Button>
        </>
      }
    >
      <form className="row" onSubmit={go}>
        <Button type="button" variant="secondary" icon={ArrowUp} disabled={!data?.parent} onClick={() => data?.parent && load(data.parent)} title="Parent folder" />
        <Input value={pathInput} onChange={(e) => { pathEditedRef.current = true; setPathInput(e.target.value); }} placeholder="/path/to/project" className="grow mono" data-testid="dir-path-input" />
        <Button type="submit" variant="secondary" data-testid="dir-go">Go</Button>
        <Button type="button" variant="secondary" icon={FolderPlus} onClick={startCreate} disabled={!data || loading} data-testid="dir-new-folder">New folder</Button>
      </form>

      {recent.length > 0 && (
        <div className="row row--wrap" style={{ gap: 6 }}>
          {recent.slice(0, 4).map((r) => (
            <button key={r} type="button" className="btn btn--ghost btn--xs" onClick={() => load(r)} title={r}>
              <Folder size={12} />{shortenPath(r, 30)}
            </button>
          ))}
        </div>
      )}

      {error && <InlineError>{error}</InlineError>}

      <div className="dirbrowser">
        {creating && data && (
          <form className="dirbrowser__new" onSubmit={submitCreate} data-testid="dirbrowser-new-folder">
            <FolderPlus size={15} className="dirbrowser__new-icon" />
            <input
              ref={newRef}
              className="input mono grow dirbrowser__new-input"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); cancelCreate(); } }}
              placeholder="Folder name"
              aria-label="New folder name"
              data-testid="dir-new-folder-input"
            />
            <button type="submit" className="iconbtn" disabled={createBusy} title="Create folder" aria-label="Create folder" data-testid="dir-new-folder-ok">
              {createBusy ? <Loader2 size={14} className="spin" /> : <Check size={14} />}
            </button>
            <button type="button" className="iconbtn" onClick={cancelCreate} title="Cancel" aria-label="Cancel new folder" data-testid="dir-new-folder-cancel">
              <X size={14} />
            </button>
          </form>
        )}
        {createError && <div className="dirbrowser__error" data-testid="dir-new-folder-error"><InlineError>{createError}</InlineError></div>}
        {loading && (
          <div className="dirbrowser__loading"><Loader2 size={16} className="spin" /><span>Reading…</span></div>
        )}
        {!loading && data && data.dirs.length === 0 && !creating && (
          <div className="dirbrowser__empty">No sub-folders here — you can still select this folder.</div>
        )}
        {!loading && data?.dirs.map((d) => (
          <button key={d.path} type="button" className="dirbrowser__row" onClick={() => load(d.path)} title={d.path} data-testid="dir-row" data-path={d.path}>
            <FolderOpen size={15} />
            <span className="truncate grow">{d.name}</span>
            {d.is_git && <span className="badge badge--violet"><GitBranch size={10} />git</span>}
            <span className="dirbrowser__chev">›</span>
          </button>
        ))}
      </div>

      {data && (
        <div className={cls('dirbrowser__current')}>
          <Folder size={13} />
          <span className="mono truncate">{data.path}</span>
          {data.is_git && <span className="badge badge--violet"><GitBranch size={10} />git repo</span>}
        </div>
      )}
    </Modal>
  );
}
