/* CodeMirror 6 code view: read-only preview or editable editor (VS Code–style colors), with
   in-file search (Ctrl+F), goto-line and a Mod-s save binding. Theme-aware via CSS variables. */

import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';
import { Compartment, EditorState, Prec } from '@codemirror/state';
import {
  EditorView, drawSelection, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers,
} from '@codemirror/view';
import { HighlightStyle, bracketMatching, indentOnInput, indentUnit, syntaxHighlighting } from '@codemirror/language';
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands';
import { openSearchPanel, search, searchKeymap } from '@codemirror/search';
import { tags as t } from '@lezer/highlight';
import { cls } from '../lib/format';
import { loadLanguageFor } from '../lib/langs';

const hlStyle = HighlightStyle.define([
  { tag: [t.keyword, t.moduleKeyword, t.controlKeyword, t.operatorKeyword, t.definitionKeyword, t.modifier], color: 'var(--hl-kw)' },
  { tag: [t.name, t.variableName, t.deleted, t.character, t.macroName], color: 'var(--hl-var)' },
  { tag: [t.propertyName, t.attributeName, t.labelName], color: 'var(--hl-attr)' },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.function(t.definition(t.variableName))], color: 'var(--hl-fn)' },
  { tag: [t.color, t.constant(t.name), t.standard(t.name), t.bool, t.number, t.integer, t.float, t.atom], color: 'var(--hl-num)' },
  { tag: [t.definition(t.name), t.separator], color: 'var(--text)' },
  { tag: [t.typeName, t.className, t.namespace, t.standard(t.typeName)], color: 'var(--hl-type)' },
  { tag: [t.operator, t.punctuation, t.bracket, t.derefOperator, t.compareOperator, t.logicOperator, t.arithmeticOperator], color: 'var(--hl-punct)' },
  { tag: [t.meta, t.comment, t.lineComment, t.blockComment, t.docComment], color: 'var(--hl-cmt)', fontStyle: 'italic' },
  { tag: [t.string, t.special(t.string), t.regexp, t.escape, t.url], color: 'var(--hl-str)' },
  { tag: [t.tagName, t.angleBracket], color: 'var(--hl-tag)' },
  { tag: [t.heading], color: 'var(--hl-kw)', fontWeight: '600' },
  { tag: [t.emphasis], fontStyle: 'italic' },
  { tag: [t.strong], fontWeight: '700' },
  { tag: [t.link], color: 'var(--hl-str)', textDecoration: 'underline' },
  { tag: [t.invalid], color: 'var(--red)' },
]);

const cmTheme = EditorView.theme(
  {
    '&': { color: 'var(--text)', backgroundColor: 'transparent', height: '100%', fontSize: '12.5px' },
    '.cm-content': { fontFamily: 'var(--font-mono)', caretColor: 'var(--text)', padding: '8px 0' },
    '.cm-scroller': { fontFamily: 'var(--font-mono)', lineHeight: '1.62', overflow: 'auto' },
    '.cm-gutters': { backgroundColor: 'transparent', color: 'var(--text-3)', border: 'none', paddingLeft: '4px' },
    '.cm-lineNumbers .cm-gutterElement': { padding: '0 12px 0 8px', minWidth: '40px', fontSize: '11.5px' },
    '.cm-activeLine': { backgroundColor: 'var(--diff-gutter)' },
    '.cm-activeLineGutter': { backgroundColor: 'transparent', color: 'var(--text-2)' },
    '.cm-selectionBackground': { backgroundColor: 'var(--accent-soft)' },
    '.cm-cursor': { borderLeftColor: 'var(--text)' },
    '.cm-panels': { backgroundColor: 'var(--panel-2)', color: 'var(--text)', borderColor: 'var(--border)' },
    '.cm-panel.cm-search': { padding: '6px 8px', fontFamily: 'var(--font-sans)', fontSize: '12px', borderBottom: '1px solid var(--border)' },
    '.cm-panel.cm-search input, .cm-panel.cm-search button, .cm-panel.cm-search label': { fontSize: '12px', color: 'var(--text)' },
    '.cm-textfield': { backgroundColor: 'var(--panel)', border: '1px solid var(--border-strong)', borderRadius: '6px', padding: '3px 7px', outline: 'none' },
    '.cm-textfield:focus': { borderColor: 'var(--accent-line)', boxShadow: 'var(--ring)' },
    '.cm-button': { backgroundImage: 'none', backgroundColor: 'var(--panel-3)', border: '1px solid var(--border)', borderRadius: '6px', padding: '3px 9px', cursor: 'pointer' },
    '.cm-button:hover': { backgroundColor: 'var(--panel-4)' },
    '.cm-searchMatch': { backgroundColor: 'var(--amber-soft)', outline: '1px solid var(--amber-line)' },
    '.cm-searchMatch.cm-searchMatch-selected': { backgroundColor: 'var(--accent-soft)', outline: '1px solid var(--accent-line)' },
    '.cm-selectionMatch': { backgroundColor: 'var(--accent-softer)' },
    '&.cm-focused': { outline: 'none' },
  },
  { dark: true },
);

export interface CodeViewHandle {
  openSearch: () => void;
  gotoLine: (line: number) => void;
  focus: () => void;
}

interface CodeViewProps {
  path: string;
  content: string;
  editable?: boolean;
  onChange?: (text: string) => void;
  onSave?: () => void;
  className?: string;
}

export const CodeView = forwardRef<CodeViewHandle, CodeViewProps>(function CodeView(
  { path, content, editable, onChange, onSave, className }, ref,
) {
  const hostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);
  const onChangeRef = useRef(onChange);
  const onSaveRef = useRef(onSave);
  const editableRef = useRef(!!editable);
  onChangeRef.current = onChange;
  onSaveRef.current = onSave;
  editableRef.current = !!editable;

  useImperativeHandle(ref, () => ({
    openSearch: () => {
      const view = viewRef.current;
      if (view) openSearchPanel(view);
    },
    gotoLine: (line: number) => {
      const view = viewRef.current;
      if (!view) return;
      const doc = view.state.doc;
      const n = Math.min(Math.max(1, Math.floor(line || 1)), doc.lines);
      const target = doc.line(n);
      view.dispatch({ selection: { anchor: target.from }, effects: EditorView.scrollIntoView(target.from, { y: 'center' }) });
      view.focus();
    },
    focus: () => viewRef.current?.focus(),
  }), []);

  // The editor instance lives for one file path; external content changes are applied below.
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    // Language grammars load lazily (per extension): start with an empty language slot and
    // reconfigure it through the compartment once the grammar chunk arrives.
    const language = new Compartment();
    const extensions = [
      lineNumbers(),
      highlightActiveLineGutter(),
      highlightActiveLine(),
      drawSelection(),
      history(),
      indentOnInput(),
      bracketMatching(),
      indentUnit.of('  '),
      syntaxHighlighting(hlStyle),
      cmTheme,
      search({ top: true }),
      keymap.of([...defaultKeymap, ...historyKeymap, ...searchKeymap, indentWithTab]),
      Prec.highest(keymap.of([{
        key: 'Mod-s',
        preventDefault: true,
        run: () => {
          onSaveRef.current?.();
          return true;
        },
      }])),
      language.of([]),
      EditorView.updateListener.of((update) => {
        if (update.docChanged && editableRef.current) onChangeRef.current?.(update.state.doc.toString());
      }),
      EditorView.contentAttributes.of({ 'aria-label': path, tabIndex: '0' }),
    ];
    if (editableRef.current) {
      extensions.push(EditorState.readOnly.of(false), EditorView.editable.of(true));
    } else {
      extensions.push(EditorState.readOnly.of(true), EditorView.editable.of(false));
    }
    const view = new EditorView({ state: EditorState.create({ doc: content, extensions }), parent: host });
    viewRef.current = view;
    let cancelled = false;
    void loadLanguageFor(path).then((lang) => {
      if (cancelled || viewRef.current !== view) return;
      if (Array.isArray(lang) && lang.length === 0) return;
      view.dispatch({ effects: language.reconfigure(lang) });
    });
    return () => {
      cancelled = true;
      view.destroy();
      viewRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  // Apply content coming from outside the editor (saved, reloaded, reverted, switched buffer).
  useEffect(() => {
    const view = viewRef.current;
    if (!view) return;
    const current = view.state.doc.toString();
    if (current !== content) {
      view.dispatch({ changes: { from: 0, to: current.length, insert: content } });
    }
  }, [content]);

  return <div ref={hostRef} className={cls('codeview', className)} data-testid="code-view" data-path={path} />;
});

export default CodeView;
