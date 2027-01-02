/* Reasoning-effort picker for the composer — changes apply from the next turn. */

import { useState } from 'react';
import { Check, Lightbulb } from 'lucide-react';
import { api } from '../lib/api';
import { cls } from '../lib/format';
import { useStore } from '../lib/store';
import type { Task } from '../lib/types';
import { useDismissable } from './ui';

const EFFORTS: { value: string | null; label: string; desc: string }[] = [
  { value: null, label: 'Model default', desc: 'Leave reasoning effort to the provider/model.' },
  { value: 'off', label: 'Off', desc: 'Disable thinking where the provider supports it.' },
  { value: 'low', label: 'Low', desc: 'Short reasoning — fastest and cheapest.' },
  { value: 'high', label: 'High', desc: 'Deeper reasoning for harder problems.' },
  { value: 'max', label: 'Max', desc: 'Maximum reasoning effort (thinking models).' },
];

function effortLabel(value: string | null | undefined): string {
  if (!value) return 'default';
  const found = EFFORTS.find((e) => e.value === value.toLowerCase());
  return found && found.value ? found.label : value;
}

export function EffortPicker({ task }: { task: Task }) {
  const toast = useStore((s) => s.toast);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const ref = useDismissable<HTMLDivElement>(open, () => setOpen(false));
  const current = (task.reasoning_effort || '').toLowerCase() || null;

  const pick = async (value: string | null) => {
    setBusy(true);
    try {
      await api.patchTask(task.id, { reasoning_effort: value });
      toast(
        'success',
        `Reasoning effort: ${effortLabel(value)}`,
        value ? 'Applies from the next turn. The conversation prefix (prompt cache) stays valid.' : 'Back to the model/provider default from the next turn.',
      );
      setOpen(false);
    } catch (err) {
      toast('error', 'Could not change the reasoning effort', (err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pop-anchor" ref={ref}>
      <button
        type="button"
        className={cls('composer-textpick composer-textpick--effort', current && 'is-set')}
        onClick={() => setOpen((o) => !o)}
        title={`Reasoning effort: ${effortLabel(current)} — click to change (applies from the next turn)`}
        data-testid="effort-picker"
      >
        <Lightbulb size={13} />
        <span className="composer-textpick__label">{effortLabel(current).toLowerCase()}</span>
      </button>
      {open && (
        <div className="popover modelpicker" style={{ bottom: 'calc(100% + 6px)', right: 0, left: 'auto', minWidth: 250 }}>
          <div className="menu__label">Reasoning effort</div>
          {EFFORTS.map((e) => {
            const active = (current || null) === e.value;
            return (
              <button
                key={e.value || 'default'}
                className={cls('menu__item', active && 'is-active')}
                disabled={busy}
                onClick={() => pick(e.value)}
                data-testid={`effort-option-${e.value || 'default'}`}
              >
                <span className="grow"><b style={{ fontWeight: 600 }}>{e.label}</b><small>{e.desc}</small></span>
                {active && <Check size={13} className="menu__check" />}
              </button>
            );
          })}
          <div className="menu__sep" />
          <div className="menu__label" style={{ textTransform: 'none', letterSpacing: 0, fontWeight: 450, lineHeight: 1.45, paddingBottom: 8 }}>
            Changing effort only changes a request parameter — the system prompt and history stay byte-identical, so prompt caching keeps working.
          </div>
        </div>
      )}
    </div>
  );
}
