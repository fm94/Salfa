/* Language detection for file previews (CodeMirror 6 languages). */

import type { Extension } from '@codemirror/state';
import { StreamLanguage, type LanguageSupport } from '@codemirror/language';
import { javascript } from '@codemirror/lang-javascript';
import { python } from '@codemirror/lang-python';
import { json } from '@codemirror/lang-json';
import { css } from '@codemirror/lang-css';
import { html } from '@codemirror/lang-html';
import { markdown } from '@codemirror/lang-markdown';
import { rust } from '@codemirror/lang-rust';
import { cpp } from '@codemirror/lang-cpp';
import { java } from '@codemirror/lang-java';
import { go } from '@codemirror/lang-go';
import { xml } from '@codemirror/lang-xml';
import { sql } from '@codemirror/lang-sql';
import { shell } from '@codemirror/legacy-modes/mode/shell';
import { yaml } from '@codemirror/legacy-modes/mode/yaml';
import { dockerFile } from '@codemirror/legacy-modes/mode/dockerfile';
import { toml } from '@codemirror/legacy-modes/mode/toml';
import { properties } from '@codemirror/legacy-modes/mode/properties';

const BY_EXT: Record<string, () => Extension> = {
  js: () => javascript(),
  mjs: () => javascript(),
  cjs: () => javascript(),
  jsx: () => javascript({ jsx: true }),
  ts: () => javascript({ typescript: true }),
  tsx: () => javascript({ typescript: true, jsx: true }),
  py: () => python(),
  pyi: () => python(),
  json: () => json(),
  jsonc: () => json(),
  css: () => css(),
  scss: () => css(),
  less: () => css(),
  html: () => html(),
  htm: () => html(),
  vue: () => html(),
  svelte: () => html(),
  md: () => markdown(),
  mdx: () => markdown(),
  markdown: () => markdown(),
  rs: () => rust(),
  c: () => cpp(),
  h: () => cpp(),
  cc: () => cpp(),
  cpp: () => cpp(),
  hpp: () => cpp(),
  java: () => java(),
  kt: () => java(),
  go: () => go(),
  xml: () => xml(),
  svg: () => xml(),
  plist: () => xml(),
  sql: () => sql(),
  sh: () => StreamLanguage.define(shell),
  bash: () => StreamLanguage.define(shell),
  zsh: () => StreamLanguage.define(shell),
  ps1: () => StreamLanguage.define(shell),
  yml: () => StreamLanguage.define(yaml),
  yaml: () => StreamLanguage.define(yaml),
  toml: () => StreamLanguage.define(toml),
  ini: () => StreamLanguage.define(properties),
  cfg: () => StreamLanguage.define(properties),
  conf: () => StreamLanguage.define(properties),
  env: () => StreamLanguage.define(properties),
  dockerfile: () => StreamLanguage.define(dockerFile),
  gitignore: () => StreamLanguage.define(shell),
  txt: () => [],
  log: () => [],
};

const BY_NAME: Record<string, string> = {
  dockerfile: 'dockerfile',
  makefile: 'sh',
  '.gitignore': 'gitignore',
  '.env': 'env',
  '.bashrc': 'sh',
  '.zshrc': 'sh',
};

const LABELS: Record<string, string> = {
  js: 'JavaScript', mjs: 'JavaScript', cjs: 'JavaScript', jsx: 'JSX', ts: 'TypeScript', tsx: 'TSX', py: 'Python',
  json: 'JSON', jsonc: 'JSON', css: 'CSS', scss: 'SCSS', less: 'LESS', html: 'HTML', htm: 'HTML', md: 'Markdown',
  markdown: 'Markdown', rs: 'Rust', c: 'C', h: 'C header', cc: 'C++', cpp: 'C++', hpp: 'C++', java: 'Java', kt: 'Kotlin',
  go: 'Go', xml: 'XML', svg: 'SVG', sql: 'SQL', sh: 'Shell', bash: 'Shell', zsh: 'Shell', ps1: 'PowerShell',
  yml: 'YAML', yaml: 'YAML', toml: 'TOML', ini: 'INI', cfg: 'Config', conf: 'Config', env: 'Env', dockerfile: 'Dockerfile',
  txt: 'Text',
};

export function extOf(path: string): string {
  const base = (path.split('/').pop() || '').toLowerCase();
  if (base.startsWith('.') && !base.slice(1).includes('.')) return base.slice(1);
  const i = base.lastIndexOf('.');
  return i >= 0 ? base.slice(i + 1) : '';
}

export function languageFor(path: string): Extension {
  const base = (path.split('/').pop() || '').toLowerCase();
  const nameKey = BY_NAME[base];
  if (nameKey) return (BY_EXT[nameKey] || (() => []))();
  if (base.startsWith('.env.')) return StreamLanguage.define(properties);
  if (base.startsWith('.env')) return StreamLanguage.define(properties);
  const ext = extOf(path);
  const fn = BY_EXT[ext];
  return fn ? fn() : [];
}

export function languageLabel(path: string): string {
  const base = (path.split('/').pop() || '').toLowerCase();
  if (BY_NAME[base]) return LABELS[BY_NAME[base]] || 'Text';
  return LABELS[extOf(path)] || 'Text';
}

/** Accent colour token used for file badges in the tree. */
export function fileTone(path: string): string {
  const ext = extOf(path);
  if (['ts', 'tsx'].includes(ext)) return 'blue';
  if (['js', 'jsx', 'mjs', 'cjs'].includes(ext)) return 'amber';
  if (['py'].includes(ext)) return 'green';
  if (['json', 'yaml', 'yml', 'toml', 'ini', 'env', 'cfg', 'conf'].includes(ext)) return 'violet';
  if (['md', 'markdown', 'txt'].includes(ext)) return 'neutral';
  if (['css', 'scss', 'less', 'html', 'htm'].includes(ext)) return 'rose';
  if (['sh', 'bash', 'zsh', 'ps1'].includes(ext)) return 'green';
  return 'neutral';
}

export type { LanguageSupport };
