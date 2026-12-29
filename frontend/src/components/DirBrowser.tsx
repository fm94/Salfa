/* Server-side directory browser (used for task working directory + review repo picker). */

import { useEffect, useMemo, useState } from 'react';
import { ArrowUp, Check, Folder, FolderOpen, GitBranch, Loader2 } from 'lucide-react';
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
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const client = useMemo(() => (target ? apiFor(target) : api), [target?.baseUrl, target?.token]);

  const load = async (path?: string) => {
    setLoading(true);
    setError('');
    try {
      const res = await client.browse(path);
      setData(res);
      setPathInput(res.path);
    } catch (err) {
      setError(parseErrorText(err));
    } finally {
      setLoading(false);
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

  return (
    <Modal
      open={open} onClose={onClose} title={title} subtitle="Browse folders on the machine that runs the Salfa backend." width={620}
      footer={
        <>
          <div className="grow muted" style={{ fontSize: 12 }}>{data ? shortenPath(data.path, 56) : ''}</div>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" icon={Check} disabled={!data} onClick={() => data && onSelect(data.path)}>{selectLabel}</Button>
        </>
      }
    >
      <form className="row" onSubmit={go}>
        <Button type="button" variant="secondary" icon={ArrowUp} disabled={!data?.parent} onClick={() => data?.parent && load(data.parent)} title="Parent folder" />
        <Input value={pathInput} onChange={(e) => setPathInput(e.target.value)} placeholder="/path/to/project" className="grow mono" />
        <Button type="submit" variant="secondary">Go</Button>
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
        {loading && (
          <div className="dirbrowser__loading"><Loader2 size={16} className="spin" /><span>Reading…</span></div>
        )}
        {!loading && data && data.dirs.length === 0 && (
          <div className="dirbrowser__empty">No sub-folders here — you can still select this folder.</div>
        )}
        {!loading && data?.dirs.map((d) => (
          <button key={d.path} type="button" className="dirbrowser__row" onClick={() => load(d.path)} title={d.path}>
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
