/* Multi-select chips with an "All" option (used for agent tool/MCP/skill allowlists). */

import { cls } from '../lib/format';

export function ChipSelect({ options, value, onChange, emptyHint }: {
  options: { value: string; label: string }[];
  value: string[] | 'all';
  onChange: (v: string[] | 'all') => void;
  emptyHint?: string;
}) {
  const all = value === 'all';
  return (
    <div className="chipselect">
      <button type="button" className={cls('chip', all && 'is-on')} onClick={() => onChange('all')}>All</button>
      {options.map((o) => {
        const on = !all && value.includes(o.value);
        return (
          <button
            key={o.value} type="button" className={cls('chip', on && 'is-on')}
            onClick={() => {
              const cur = all ? [] : value;
              onChange(on ? cur.filter((x) => x !== o.value) : [...cur, o.value]);
            }}
          >
            {o.label}
          </button>
        );
      })}
      {!all && value.length === 0 && <span className="muted" style={{ fontSize: 11.5 }}>{emptyHint || 'none selected'}</span>}
    </div>
  );
}

export default ChipSelect;
