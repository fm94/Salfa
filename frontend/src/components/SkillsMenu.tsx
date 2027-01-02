/* Skills dropdown in the conversation header: choose which skills enter THIS chat's prompt. */

import { useEffect, useMemo, useState } from 'react';
import { Check, ChevronDown, Loader2, Sparkles } from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText } from '../lib/format';
import { useStore } from '../lib/store';
import type { SkillInfo, Task } from '../lib/types';
import { useDismissable } from './ui';

/** Same lightweight store merge used by the rest of the task header controls. */
function applyTaskToStore(task: Task): void {
  useStore.setState((s) => ({ tasks: { ...s.tasks, [task.id]: task } }));
}

export function SkillsMenu({ task }: { task: Task }) {
  const skillsVersion = useStore((s) => s.skillsVersion);
  const toast = useStore((s) => s.toast);
  const [open, setOpen] = useState(false);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState<string | null>(null);
  const anchorRef = useDismissable<HTMLDivElement>(open, () => setOpen(false));

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api.skills()
      .then((res) => { if (!cancelled) setSkills(res.skills); })
      .catch((err) => { if (!cancelled) toast('error', 'Could not load skills', parseErrorText(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [skillsVersion, toast]);

  const quick = task.kind === 'quick';
  const explicit = Array.isArray(task.skills_enabled) ? task.skills_enabled : null;
  const usable = useMemo(() => skills.filter((s) => s.enabled !== false), [skills]);

  // Untouched tasks follow the global catalog (all enabled skills); untouched quick chats
  // start with no skills injected until the user enables some here.
  const selected = useMemo(() => {
    if (explicit) return new Set(explicit);
    return new Set(quick ? [] : usable.map((s) => s.name));
  }, [explicit, quick, usable]);

  const checkedCount = usable.filter((s) => selected.has(s.name)).length;
  const totalCount = usable.length;

  const toggle = async (skill: SkillInfo) => {
    if (skill.enabled === false || saving) return;
    const isOn = selected.has(skill.name);
    const next = usable
      .filter((s) => (s.name === skill.name ? !isOn : selected.has(s.name)))
      .map((s) => s.name);
    setSaving(skill.name);
    try {
      const res = await api.patchTask(task.id, { skills_enabled: next });
      applyTaskToStore(res.task);
      if (!isOn) {
        toast('info', `${skill.name} enabled for this chat`, 'Its name and description enter the skill index; the agent loads the full skill with skill_view when it applies.');
      }
    } catch (err) {
      toast('error', 'Could not update skills for this chat', parseErrorText(err));
    } finally {
      setSaving(null);
    }
  };

  return (
    <div className="pop-anchor" ref={anchorRef}>
      <button
        type="button"
        className={cls('state-pill skill-pill', checkedCount > 0 && 'has-skills', open && 'is-open')}
        onClick={() => setOpen((o) => !o)}
        title={`Skills injected into this chat: ${checkedCount} of ${totalCount} enabled — click to choose`}
        aria-haspopup="menu" aria-expanded={open}
        data-testid="skills-pill" data-skills-on={checkedCount} data-skills-total={totalCount}
      >
        <Sparkles size={12} />
        <span>Skills</span>
        <b className="skill-pill__count" data-testid="skills-count">{checkedCount}</b>
        <ChevronDown size={12} />
      </button>
      {open && (
        <div className="popover skills-menu" style={{ top: 'calc(100% + 6px)', right: 0, left: 'auto' }} data-testid="skills-menu">
          <div className="menu__label">
            Skills for this chat
            <span className="skills-menu__hint">{checkedCount} of {totalCount} injected</span>
          </div>
          {loading && skills.length === 0 && (
            <div className="skills-menu__empty"><Loader2 size={13} className="spin" /> Loading skills…</div>
          )}
          {!loading && skills.length === 0 && (
            <div className="skills-menu__empty">No skills installed yet.</div>
          )}
          {skills.map((s) => {
            const offGlobally = s.enabled === false;
            const checked = !offGlobally && selected.has(s.name);
            return (
              <label
                key={s.name}
                className={cls('skills-menu__item', checked && 'is-on', offGlobally && 'is-off')}
                title={offGlobally ? 'Disabled globally in Skills settings' : s.description}
                data-testid="skill-option" data-skill-name={s.name} data-checked={checked ? '1' : '0'}
              >
                <input
                  type="checkbox"
                  className="skills-menu__check"
                  checked={checked}
                  disabled={offGlobally || saving !== null}
                  onChange={() => void toggle(s)}
                  data-testid={`skill-toggle-${s.name}`}
                />
                <span className="skills-menu__body">
                  <span className="skills-menu__name">
                    {s.name}
                    {s.category && <small>{s.category}</small>}
                  </span>
                  <span className="skills-menu__desc">
                    {offGlobally ? 'Disabled globally in Skills settings' : s.description}
                  </span>
                </span>
                {saving === s.name
                  ? <Loader2 size={12} className="spin" />
                  : checked ? <Check size={13} className="menu__check" /> : null}
              </label>
            );
          })}
          <div className="skills-menu__note">
            Only the name and description are injected into this chat's system prompt (a list, not the full skill bodies). The agent loads a skill's content on demand with <span className="mono">skill_view</span>.
          </div>
        </div>
      )}
    </div>
  );
}

export default SkillsMenu;
