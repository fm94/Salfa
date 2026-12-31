/* Notes tab: a persistent per-task list of free-form notes (never sent to the model). */

import { useState, type FormEvent } from 'react';
import { Check, Pencil, Plus, StickyNote, Trash2, X } from 'lucide-react';
import { api } from '../lib/api';
import { relativeTime } from '../lib/format';
import { useStore } from '../lib/store';
import type { Task, TaskNote } from '../lib/types';
import { Button, InlineError } from '../components/ui';

function applyTaskToStore(task: Task): void {
  useStore.setState((s) => ({ tasks: { ...s.tasks, [task.id]: task } }));
}

export function NotesTab({ task }: { task: Task }) {
  const toast = useStore((s) => s.toast);
  const notes = task.notes || [];
  const [text, setText] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const value = text.trim();
    if (!value) {
      setError('Write a note first.');
      return;
    }
    setBusy('add');
    setError('');
    try {
      const res = await api.addNote(task.id, value);
      applyTaskToStore(res.task);
      setText('');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const beginEdit = (note: TaskNote) => {
    setEditingId(note.id);
    setDraft(note.text);
    setError('');
  };

  const saveEdit = async (noteId: string) => {
    const value = draft.trim();
    if (!value) {
      setError('A note cannot be empty.');
      return;
    }
    setBusy(noteId);
    setError('');
    try {
      const res = await api.updateNote(task.id, noteId, value);
      applyTaskToStore(res.task);
      setEditingId(null);
      setDraft('');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const remove = async (noteId: string) => {
    setBusy(noteId);
    setError('');
    try {
      const res = await api.deleteNote(task.id, noteId);
      applyTaskToStore(res.task);
      if (editingId === noteId) {
        setEditingId(null);
        setDraft('');
      }
    } catch (err) {
      toast('error', 'Could not delete the note', (err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="notes" data-testid="notes-tab">
      <form className="notes__composer" onSubmit={(e) => void submit(e)} data-testid="notes-form">
        <textarea
          className="textarea notes__input"
          rows={3}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
          placeholder="Write a note…"
          aria-label="New note"
          data-testid="notes-input"
        />
        <div className="notes__composer-row">
          <span className="notes__hint">Notes are saved with this task and never sent to the model.</span>
          <Button type="submit" variant="primary" size="sm" icon={Plus} loading={busy === 'add'} disabled={!text.trim()} data-testid="notes-add">
            Add note
          </Button>
        </div>
      </form>

      {error && <div className="notes__error"><InlineError>{error}</InlineError></div>}

      {notes.length === 0 ? (
        <div className="notes__empty" data-testid="notes-empty">
          <StickyNote size={22} strokeWidth={1.6} />
          <span>No notes yet. Add the first one above.</span>
        </div>
      ) : (
        <div className="notes__list" data-testid="notes-list">
          {notes.map((note) => (
            <article key={note.id} className="note-item" data-testid="note-item" data-note-id={note.id}>
              {editingId === note.id ? (
                <>
                  <textarea
                    className="textarea notes__input"
                    rows={3}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                        e.preventDefault();
                        void saveEdit(note.id);
                      } else if (e.key === 'Escape') {
                        e.preventDefault();
                        setEditingId(null);
                        setDraft('');
                      }
                    }}
                    aria-label="Edit note"
                    data-testid="note-edit-input"
                    autoFocus
                  />
                  <div className="note-item__actions">
                    <Button size="sm" variant="primary" icon={Check} loading={busy === note.id} onClick={() => void saveEdit(note.id)} data-testid="note-save">Save</Button>
                    <Button size="sm" variant="ghost" icon={X} onClick={() => { setEditingId(null); setDraft(''); }} data-testid="note-cancel">Cancel</Button>
                  </div>
                </>
              ) : (
                <>
                  <div className="note-item__text" data-testid="note-text">{note.text}</div>
                  <div className="note-item__foot">
                    <span className="note-item__time">{relativeTime(note.updated_at || note.created_at)}</span>
                    <div className="note-item__actions">
                      <Button size="sm" variant="ghost" icon={Pencil} onClick={() => beginEdit(note)} data-testid="note-edit">Edit</Button>
                      <Button size="sm" variant="ghost" icon={Trash2} loading={busy === note.id} onClick={() => void remove(note.id)} data-testid="note-delete" title="Delete note" aria-label="Delete note" />
                    </div>
                  </div>
                </>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
