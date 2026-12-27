/* Skills page: premade/installed/learned skills — browse, edit, install, enable/disable. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUp, BookOpen, Bot, Download, Pencil, Plus, Save, Sparkles, Trash2 } from 'lucide-react';
import { api } from '../lib/api';
import { cls, parseErrorText, relativeTime } from '../lib/format';
import { useStore } from '../lib/store';
import type { SkillDraft, SkillInfo } from '../lib/types';
import { Badge, Button, EmptyState, Field, InlineError, Input, Modal, PageHeader, Segmented, Switch, Textarea } from '../components/ui';

const ORIGIN_TONE: Record<string, 'neutral' | 'accent' | 'green' | 'blue' | 'violet'> = {
  builtin: 'neutral', user: 'accent', installed: 'blue', learned: 'violet',
};

interface EditState {
  mode: 'new' | 'edit';
  name: string;
  description: string;
  body: string;
  category: string;
  origin: string;
  files: string[];
  path: string;
}

export function SkillsPage() {
  const skillsVersion = useStore((s) => s.skillsVersion);
  const settings = useStore((s) => s.settings);
  const toast = useStore((s) => s.toast);
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [dir, setDir] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [edit, setEdit] = useState<EditState | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [installing, setInstalling] = useState(false);
  const [installOpen, setInstallOpen] = useState(false);
  const [sourceType, setSourceType] = useState<'git' | 'zip' | 'path'>('git');
  const [sourceValue, setSourceValue] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [assistantOpen, setAssistantOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.skills();
      setSkills(res.skills);
      setDir(res.builtin_dir);
      setLoaded(true);
    } catch (err) {
      toast('error', 'Could not load skills', parseErrorText(err));
    }
  }, [toast]);

  useEffect(() => {
    void load();
  }, [load, skillsVersion]);

  const openNew = () => {
    setEdit({ mode: 'new', name: '', description: '', body: '# My skill\n\n## When to use\n\n- …\n\n## Steps\n\n1. …\n', category: '', origin: 'user', files: [], path: '' });
    setError('');
  };

  const openEdit = async (s: SkillInfo) => {
    setError('');
    try {
      const detail = await api.skill(s.name);
      setEdit({
        mode: 'edit', name: detail.name, description: detail.description, body: detail.content || '', category: detail.category || '',
        origin: detail.origin, files: detail.files || [], path: detail.path || '',
      });
    } catch (err) {
      toast('error', 'Could not open the skill', (err as Error).message);
    }
  };

  const save = async () => {
    if (!edit) return;
    setError('');
    if (edit.mode === 'new' && !edit.name.trim()) {
      setError('Give the skill a name.');
      return;
    }
    if (!edit.description.trim()) {
      setError('A skill needs a one-line description — it is what the model sees in the skill index.');
      return;
    }
    setSaving(true);
    try {
      if (edit.mode === 'new') {
        await api.createSkill({ name: edit.name.trim(), description: edit.description.trim(), body: edit.body, ...(edit.category.trim() ? { category: edit.category.trim() } : {}) });
        toast('success', 'Skill created', edit.name.trim());
      } else {
        await api.updateSkill(edit.name, { description: edit.description.trim(), body: edit.body });
        toast('success', 'Skill saved', edit.name);
      }
      setEdit(null);
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (s: SkillInfo, enabled: boolean) => {
    setSkills((prev) => prev.map((x) => (x.name === s.name ? { ...x, enabled } : x)));
    try {
      await api.updateSkill(s.name, { enabled });
    } catch (err) {
      toast('error', 'Could not update the skill', (err as Error).message);
      await load();
    }
  };

  const remove = async (name: string) => {
    try {
      await api.deleteSkill(name);
      toast('info', 'Skill deleted', name);
      setConfirmDelete(null);
      setEdit(null);
      await load();
    } catch (err) {
      toast('error', 'Could not delete the skill', (err as Error).message);
    }
  };

  const install = async () => {
    setError('');
    if (!sourceValue.trim()) {
      setError('Give a git URL, a zip file path or a folder path (on the backend host).');
      return;
    }
    setInstalling(true);
    try {
      const res = await api.installSkill(sourceType, sourceValue.trim());
      toast('success', 'Skills installed', res.installed.join(', ') || 'done');
      setInstallOpen(false);
      setSourceValue('');
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setInstalling(false);
    }
  };

  const disabledCount = settings?.skills.disabled?.length || 0;

  return (
    <>
      <div className="page-scroll">
        <PageHeader
          icon={BookOpen} title="Skills"
          subtitle="Reusable procedures in the SKILL.md format (Hermes / Anthropic Agent Skills compatible). Only name + description enter the prompt; the body loads on demand via skill_view, so your cache stays intact."
          actions={
            <>
              <Button variant="secondary" icon={Sparkles} onClick={() => setAssistantOpen(true)} data-testid="skill-assistant">Create with assistant</Button>
              <Button variant="secondary" icon={Download} onClick={() => { setError(''); setInstallOpen(true); }} data-testid="install-skill">Install…</Button>
              <Button variant="primary" icon={Plus} onClick={openNew} data-testid="new-skill">New skill</Button>
            </>
          }
        />
        <div className="page-body">
          {loaded && <div className="muted" style={{ fontSize: 12 }}>{skills.length} skill{skills.length === 1 ? '' : 's'} · {disabledCount} disabled · loaded from <span className="mono">{dir}</span> and your skills folder</div>}
          {loaded && skills.length === 0 && (
            <EmptyState icon={BookOpen} title="No skills yet" hint="Create one manually or let the learning system grow skills from your conversations." action={<Button variant="primary" icon={Plus} onClick={openNew}>New skill</Button>} />
          )}
          <div className="skill-grid">
            {skills.map((s) => (
              <div key={s.name} className={cls('skill-card', !s.enabled && 'is-off')} data-testid="skill-card" data-skill={s.name}>
                <div className="skill-card__top">
                  <span className="skill-card__icon"><BookOpen size={15} /></span>
                  <div className="grow min0">
                    <div className="skill-card__name truncate">{s.name}</div>
                    <div className="row" style={{ gap: 5, marginTop: 3 }}>
                      <Badge tone={ORIGIN_TONE[s.origin] || 'neutral'}>{s.origin}</Badge>
                      {s.category && <Badge>{s.category}</Badge>}
                    </div>
                  </div>
                  <Switch checked={s.enabled} onChange={(v) => toggle(s, v)} label={`Enable ${s.name}`} />
                </div>
                <div className="skill-card__desc">{s.description || 'No description'}</div>
                <div className="skill-card__actions">
                  <Button size="xs" variant="ghost" icon={s.origin === 'builtin' ? BookOpen : Pencil} onClick={() => openEdit(s)} data-testid="skill-open">
                    {s.origin === 'builtin' ? 'View' : 'Edit'}
                  </Button>
                  {s.origin !== 'builtin' && (
                    <button className="iconbtn iconbtn--danger" title="Delete skill" onClick={() => setConfirmDelete(s.name)} data-testid="skill-delete"><Trash2 size={13} /></button>
                  )}
                  {s.origin === 'learned' && <span className="muted skill-card__hint"><Sparkles size={11} /> learned from a session</span>}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <Modal
        open={!!edit} onClose={() => setEdit(null)} width={800}
        title={edit?.mode === 'new' ? 'New skill' : `${edit?.origin === 'builtin' ? 'Skill' : 'Edit skill'} — ${edit?.name}`}
        subtitle={edit?.origin === 'builtin' ? 'Built-in skills are read-only. Create a new skill (or install one) to customise.' : 'SKILL.md content — instructions the agent loads with skill_view(name).'}
        footer={
          <>
            {edit?.mode === 'edit' && edit.origin !== 'builtin' && (
              <Button variant="ghost" className="btn--danger" icon={Trash2} onClick={() => setConfirmDelete(edit.name)}>Delete</Button>
            )}
            <span className="grow" />
            <Button variant="ghost" onClick={() => setEdit(null)}>Close</Button>
            {edit?.origin !== 'builtin' && <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-skill">Save skill</Button>}
          </>
        }
      >
        {error && <InlineError>{error}</InlineError>}
        {edit && (
          <>
            <div className="grid-2">
              <Field label="Name" hint="Lowercase letters, digits and dashes."><Input className="mono" value={edit.name} disabled={edit.mode !== 'new'} onChange={(e) => setEdit({ ...edit, name: e.target.value })} placeholder="deploy-checklist" data-testid="skill-name" /></Field>
              <Field label="Category (optional)"><Input value={edit.category} disabled={edit.mode !== 'new' || edit.origin === 'builtin'} onChange={(e) => setEdit({ ...edit, category: e.target.value })} placeholder="ops" /></Field>
            </div>
            <Field label="Description" hint="One line shown in the prompt index — say when to use it."><Input value={edit.description} disabled={edit.origin === 'builtin'} onChange={(e) => setEdit({ ...edit, description: e.target.value })} data-testid="skill-description" /></Field>
            <Field label="SKILL.md body">
              <Textarea className="textarea--mono" rows={16} value={edit.body} disabled={edit.origin === 'builtin'} onChange={(e) => setEdit({ ...edit, body: e.target.value })} spellCheck={false} data-testid="skill-body" />
            </Field>
            {edit.files.length > 0 && (
              <div>
                <div className="field__label" style={{ marginBottom: 4 }}>Linked files</div>
                <div className="row row--wrap">{edit.files.map((f) => <span key={f} className="badge badge--mono">{f}</span>)}</div>
              </div>
            )}
            {edit.path && <div className="muted mono" style={{ fontSize: 11.5 }}>{edit.path}</div>}
          </>
        )}
      </Modal>

      <Modal
        open={installOpen} onClose={() => setInstallOpen(false)} width={560} title="Install skills"
        subtitle="Installs SKILL.md folders into ~/.salfa/skills/. Works with Hermes skills, Anthropic Agent Skills and any repo that ships SKILL.md."
        footer={<><Button variant="ghost" onClick={() => setInstallOpen(false)}>Cancel</Button><Button variant="primary" icon={Download} loading={installing} onClick={install} data-testid="install-skill-run">Install</Button></>}
      >
        {error && <InlineError>{error}</InlineError>}
        <Field label="Source">
          <Segmented
            size="md" value={sourceType} onChange={setSourceType}
            options={[{ value: 'git', label: 'Git URL' }, { value: 'zip', label: 'Zip file' }, { value: 'path', label: 'Folder' }]}
          />
        </Field>
        <Field
          label={sourceType === 'git' ? 'Repository URL' : sourceType === 'zip' ? 'Zip file path' : 'Folder path'}
          hint={sourceType === 'path' ? 'Path on the backend host. Each folder containing SKILL.md is installed.' : sourceType === 'zip' ? 'Path to a .zip on the backend host.' : 'Cloned with git; every SKILL.md found is installed.'}
        >
          <Input
            className="mono" value={sourceValue} onChange={(e) => setSourceValue(e.target.value)}
            placeholder={sourceType === 'git' ? 'https://github.com/owner/skills-repo' : sourceType === 'zip' ? '/home/you/skills.zip' : '/home/you/skills-folder'}
            data-testid="install-skill-value"
          />
        </Field>
      </Modal>

      <SkillAssistantModal
        open={assistantOpen}
        onClose={() => setAssistantOpen(false)}
        onUseDraft={(d) => {
          setAssistantOpen(false);
          setEdit({ mode: 'new', name: d.name, description: d.description, body: d.body, category: d.category || '', origin: 'user', files: [], path: '' });
          setError('');
          toast('info', 'Draft loaded into the editor', 'Review it and press Save skill.');
        }}
        onSaved={() => { setAssistantOpen(false); void load(); }}
      />

      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} width={420} title="Delete this skill?" subtitle={confirmDelete || ''}
        footer={<><Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button><Button variant="danger" onClick={() => confirmDelete && remove(confirmDelete)} data-testid="confirm-delete-skill">Delete skill</Button></>}
      >
        <div className="muted" style={{ fontSize: 12.5 }}>The skill folder and its linked files are removed from disk.</div>
        <div className="muted" style={{ fontSize: 11.5, marginTop: 6 }}>{relativeTime(Date.now() / 1000)} — this cannot be undone from the UI.</div>
      </Modal>
    </>
  );
}

export default SkillsPage;


/* ------------------------------------------------------------ skill creator assistant */

interface AssistantMsg { role: 'user' | 'assistant'; content: string }

function SkillAssistantModal({ open, onClose, onUseDraft, onSaved }: {
  open: boolean;
  onClose: () => void;
  onUseDraft: (d: SkillDraft) => void;
  onSaved: () => void;
}) {
  const toast = useStore((s) => s.toast);
  const [messages, setMessages] = useState<AssistantMsg[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [draft, setDraft] = useState<SkillDraft | null>(null);
  const [error, setError] = useState('');
  const [savingDraft, setSavingDraft] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!open) return;
    setMessages([]);
    setInput('');
    setDraft(null);
    setError('');
    setSending(false);
  }, [open]);

  useEffect(() => {
    if (open) {
      const t = window.setTimeout(() => inputRef.current?.focus(), 60);
      return () => window.clearTimeout(t);
    }
  }, [open]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, draft, sending]);

  const send = async () => {
    const text = input.trim();
    if (!text || sending) return;
    const next: AssistantMsg[] = [...messages, { role: 'user', content: text }];
    setMessages(next);
    setInput('');
    setSending(true);
    setError('');
    try {
      const res = await api.skillAssist(next);
      setMessages([...next, { role: 'assistant', content: res.reply }]);
      if (res.skill) setDraft(res.skill);
    } catch (err) {
      setError(parseErrorText(err));
    } finally {
      setSending(false);
      inputRef.current?.focus();
    }
  };

  const saveDraftNow = async () => {
    if (!draft) return;
    setSavingDraft(true);
    try {
      await api.createSkill({ name: draft.name, description: draft.description, body: draft.body, ...(draft.category ? { category: draft.category } : {}) });
      toast('success', 'Skill saved', draft.name);
      onSaved();
    } catch (err) {
      setError(parseErrorText(err));
    } finally {
      setSavingDraft(false);
    }
  };

  const reset = () => {
    setMessages([]);
    setDraft(null);
    setError('');
    setInput('');
    inputRef.current?.focus();
  };

  return (
    <Modal
      open={open} onClose={onClose} width={680}
      title="Skill creator assistant"
      subtitle="Describe the procedure you want to keep — the assistant asks what it needs, then drafts a complete SKILL.md you can review and save."
      footer={
        <>
          {messages.length > 0 && <Button variant="ghost" size="sm" onClick={reset} data-testid="skill-assist-reset">Start over</Button>}
          <span className="grow" />
          <Button variant="ghost" onClick={onClose}>Close</Button>
        </>
      }
    >
      <div className="skillassist" data-testid="skill-assistant-modal">
        <div className="skillassist__log" ref={listRef}>
          {messages.length === 0 && (
            <div className="skillassist__empty">
              <Bot size={20} />
              <b>What should the skill do?</b>
              <span>For example: “a checklist for cutting a release”, “how we debug flaky Playwright tests”, or paste a procedure you just followed in a task.</span>
              <div className="skillassist__examples">
                {['A checklist for cutting a release', 'How we debug flaky Playwright tests', 'A procedure to migrate a database safely'].map((ex) => (
                  <button key={ex} type="button" className="btn btn--ghost btn--xs" onClick={() => setInput(ex)}>{ex}</button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={cls('sa-msg', `sa-msg--${m.role}`)} data-testid={`skill-assist-msg-${m.role}`}>
              <div className="sa-msg__body">
                {m.role === 'assistant' ? <pre className="sa-msg__pre">{m.content}</pre> : m.content}
              </div>
            </div>
          ))}
          {sending && (
            <div className="sa-msg sa-msg--assistant">
              <div className="sa-msg__body"><span className="muted">Drafting…</span></div>
            </div>
          )}
        </div>

        {draft && (
          <div className="sa-draft" data-testid="skill-assist-draft">
            <div className="sa-draft__head">
              <Sparkles size={13} />
              <b>Skill draft</b>
              <span className="mono sa-draft__name">{draft.name}</span>
              {draft.category && <Badge>{draft.category}</Badge>}
            </div>
            <div className="sa-draft__desc">{draft.description}</div>
            <pre className="sa-draft__body">{draft.body.slice(0, 600)}{draft.body.length > 600 ? '\n…' : ''}</pre>
            <div className="row" style={{ gap: 8 }}>
              <Button variant="primary" size="sm" icon={Pencil} onClick={() => onUseDraft(draft)} data-testid="skill-assist-use">Use in editor</Button>
              <Button variant="secondary" size="sm" icon={Save} loading={savingDraft} onClick={() => void saveDraftNow()} data-testid="skill-assist-save">Save skill now</Button>
            </div>
          </div>
        )}

        {error && <InlineError>{error}</InlineError>}

        <div className="skillassist__composer">
          <textarea
            ref={inputRef} className="skillassist__input" rows={2} value={input}
            placeholder="Describe the skill, answer the assistant's questions, or say “write it”…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send();
              }
            }}
            data-testid="skill-assist-input"
          />
          <button className="composer__send" onClick={() => void send()} disabled={!input.trim() || sending} title="Send (Enter)" data-testid="skill-assist-send">
            <ArrowUp size={15} strokeWidth={2.4} />
          </button>
        </div>
      </div>
    </Modal>
  );
}
