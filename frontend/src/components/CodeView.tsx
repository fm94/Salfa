/* Read-only CodeMirror 6 code viewer with VS Code–style syntax colors (theme-aware via CSS vars). */

import { useEffect, useRef } from 'react';
import { EditorState } from '@codemirror/state';
import { EditorView, drawSelection, highlightActiveLineGutter, lineNumbers } from '@codemirror/view';
import { HighlightStyle, bracketMatching, indentOnInput, syntaxHighlighting } from '@codemirror/language';
import { tags as t } from '@lezer/highlight';
import { languageFor } from '../lib/langs';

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
    '&.cm-focused': { outline: 'none' },
  },
  { dark: true },
);

export function CodeView({ path, content, className }: { path: string; content: string; className?: string }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<EditorView | null>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const state = EditorState.create({
      doc: content,
      extensions: [
        lineNumbers(),
        highlightActiveLineGutter(),
        drawSelection(),
        EditorState.readOnly.of(true),
        EditorView.editable.of(false),
        syntaxHighlighting(hlStyle),
        indentOnInput(),
        bracketMatching(),
        cmTheme,
        languageFor(path),
        EditorView.contentAttributes.of({ 'aria-label': path, tabIndex: '0' }),
      ],
    });
    const view = new EditorView({ state, parent: host });
    viewRef.current = view;
    return () => {
      view.destroy();
      viewRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, content]);

  return <div ref={hostRef} className={`codeview ${className || ''}`} data-testid="code-view" data-path={path} />;
}

export default CodeView;
