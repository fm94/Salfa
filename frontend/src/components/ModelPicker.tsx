/* Model picker popover for the composer — switching keeps the conversation. */

import { useState } from 'react';
import { Check, ChevronRight, Cpu } from 'lucide-react';
import { api } from '../lib/api';
import { cls, shortModel } from '../lib/format';
import { useStore } from '../lib/store';
import type { Task } from '../lib/types';
import { useDismissable } from './ui';

export function ModelPicker({ task }: { task: Task }) {
  const settings = useStore((s) => s.settings);
  const toast = useStore((s) => s.toast);
  const [open, setOpen] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const ref = useDismissable<HTMLDivElement>(open, () => setOpen(false));
  const providers = Object.entries(settings?.providers || {}).filter(([, p]) => p.enabled);
  const toggleOpen = () => {
    const next = !open;
    setOpen(next);
    // Always open with every provider collapsed; one click opens a single provider.
    setExpanded(null);
  };

  const pick = async (pid: string, mid: string) => {
    setBusy(`${pid}/${mid}`);
    try {
      await api.switchModel(task.id, pid, mid);
      toast('success', 'Model switched', `Next turn runs on ${shortModel(mid)}. The conversation prefix is unchanged.`);
      setOpen(false);
    } catch (err) {
      toast('error', 'Could not switch the model', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="pop-anchor" ref={ref}>
      <button
        type="button" className="composer-textpick composer-textpick--model"
        onClick={toggleOpen} title="Switch model" data-testid="model-picker"
      >
        <Cpu size={13} />
        <span className="composer-textpick__label">{shortModel(task.model)}</span>
      </button>
      {open && (
        <div className="popover modelpicker" style={{ bottom: 'calc(100% + 6px)', right: 0, left: 'auto' }}>
          {providers.length === 0 && <div className="menu__label">No providers configured</div>}
          {providers.map(([pid, p]) => {
            const isOpen = expanded === pid;
            const isCurrent = task.provider_id === pid;
            return (
              <div key={pid} className="modelpicker__group">
                <button
                  type="button"
                  className={cls('modelpicker__provider', isOpen && 'is-open', isCurrent && 'is-current')}
                  onClick={() => setExpanded(isOpen ? null : pid)}
                  aria-expanded={isOpen}
                  data-testid="model-provider-toggle"
                  data-provider={pid}
                >
                  <ChevronRight size={13} className={cls('modelpicker__chev', isOpen && 'is-open')} />
                  <span className="truncate grow">{p.name || pid}</span>
                  {isCurrent && <span className="modelpicker__current mono" title={`Current model: ${task.model}`}>{shortModel(task.model)}</span>}
                  <span className="modelpicker__count">{p.models.length}</span>
                </button>
                {isOpen && (
                  <div className="modelpicker__models" data-testid="model-provider-models">
                    {p.models.length === 0 && <div className="menu__item" style={{ opacity: 0.5 }}>No models</div>}
                    {p.models.map((m) => {
                      const active = isCurrent && task.model === m.id;
                      return (
                        <button key={m.id} className={cls('menu__item', active && 'is-active')} disabled={!!busy} onClick={() => pick(pid, m.id)}>
                          <span className="truncate grow">{m.id}</span>
                          {active ? <Check size={13} className="menu__check" /> : null}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
          <div className="menu__sep" />
          <div className="menu__label" style={{ textTransform: 'none', letterSpacing: 0, fontWeight: 450, lineHeight: 1.45, paddingBottom: 8 }}>
            Click a provider to show its models. Switching keeps the whole conversation. Prefix caches stay valid per provider; a new provider starts a cold cache.
          </div>
        </div>
      )}
    </div>
  );
}
