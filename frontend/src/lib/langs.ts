/* Language detection for file previews (CodeMirror 6 languages, loaded on demand).
   The grammar/highlight packages are dynamic imports: opening a Python file does not load
   the Rust/Java/HTML/SQL tokenizers, and the Files tab chunk shrinks accordingly. */

import type { Extension } from '@codemirror/state';
import { StreamLanguage } from '@codemirror/language';

type Loader = () => Promise<Extension>;

const loaders: Record<string, Loader> = {
  javascript: async () => (await import('@codemirror/lang-javascript')).javascript(),
  jsx: async () => (await import('@codemirror/lang-javascript')).javascript({ jsx: true }),
  ts: async () => (await import('@codemirror/lang-javascript')).javascript({ typescript: true }),
  tsx: async () => (await import('@codemirror/lang-javascript')).javascript({ typescript: true, jsx: true }),
  python: async () => (await import('@codemirror/lang-python')).python(),
  json: async () => (await import('@codemirror/lang-json')).json(),
  css: async () => (await import('@codemirror/lang-css')).css(),
  html: async () => (await import('@codemirror/lang-html')).html(),
  markdown: async () => (await import('@codemirror/lang-markdown')).markdown(),
  rust: async () => (await import('@codemirror/lang-rust')).rust(),
  cpp: async () => (await import('@codemirror/lang-cpp')).cpp(),
  java: async () => (await import('@codemirror/lang-java')).java(),
  go: async () => (await import('@codemirror/lang-go')).go(),
  xml: async () => (await import('@codemirror/lang-xml')).xml(),
  sql: async () => (await import('@codemirror/lang-sql')).sql(),
  shell: async () => StreamLanguage.define((await import('@codemirror/legacy-modes/mode/shell')).shell),
  yaml: async () => StreamLanguage.define((await import('@codemirror/legacy-modes/mode/yaml')).yaml),
  dockerfile: async () => StreamLanguage.define((await import('@codemirror/legacy-modes/mode/dockerfile')).dockerFile),
  toml: async () => StreamLanguage.define((await import('@codemirror/legacy-modes/mode/toml')).toml),
  properties: async () => StreamLanguage.define((await import('@codemirror/legacy-modes/mode/properties')).properties),
};

// extension / file name → loader key ("" = plain text, no grammar needed)
const BY_EXT: Record<string, string> = {
  js: 'javascript', mjs: 'javascript', cjs: 'javascript',
  jsx: 'jsx',
  ts: 'ts', tsx: 'tsx',
  py: 'python', pyi: 'python',
  json: 'json', jsonc: 'json',
  css: 'css', scss: 'css', less: 'css',
  html: 'html', htm: 'html', vue: 'html', svelte: 'html',
  md: 'markdown', mdx: 'markdown', markdown: 'markdown',
  rs: 'rust',
  c: 'cpp', h: 'cpp', cc: 'cpp', cpp: 'cpp', hpp: 'cpp',
  java: 'java', kt: 'java',
  go: 'go',
  xml: 'xml', svg: 'xml', plist: 'xml',
  sql: 'sql',
  sh: 'shell', bash: 'shell', zsh: 'shell', ps1: 'shell', gitignore: 'shell',
  yml: 'yaml', yaml: 'yaml',
  toml: 'toml',
  ini: 'properties', cfg: 'properties', conf: 'properties', env: 'properties',
  dockerfile: 'dockerfile',
  txt: '', log: '',
};

const BY_NAME: Record<string, string> = {
  dockerfile: 'dockerfile',
  makefile: 'shell',
  '.gitignore': 'shell',
  '.env': 'properties',
  '.bashrc': 'shell',
  '.zshrc': 'shell',
};

const LABELS: Record<string, string> = {
  javascript: 'JavaScript', jsx: 'JSX', ts: 'TypeScript', tsx: 'TSX', python: 'Python',
  json: 'JSON', css: 'CSS', html: 'HTML', markdown: 'Markdown', rust: 'Rust', cpp: 'C/C++',
  java: 'Java', go: 'Go', xml: 'XML', sql: 'SQL', shell: 'Shell', yaml: 'YAML', toml: 'TOML',
  dockerfile: 'Dockerfile', properties: 'Env',
};

const EXT_LABELS: Record<string, string> = {
  js: 'JavaScript', mjs: 'JavaScript', cjs: 'JavaScript', jsx: 'JSX', ts: 'TypeScript', tsx: 'TSX', py: 'Python',
  json: 'JSON', jsonc: 'JSON', css: 'CSS', scss: 'SCSS', less: 'LESS', html: 'HTML', htm: 'HTML', md: 'Markdown',
  markdown: 'Markdown', rs: 'Rust', c: 'C', h: 'C header', cc: 'C++', cpp: 'C++', hpp: 'C++', java: 'Java', kt: 'Kotlin',
  go: 'Go', xml: 'XML', svg: 'SVG', sql: 'SQL', sh: 'Shell', bash: 'Shell', zsh: 'Shell', ps1: 'PowerShell',
  yml: 'YAML', yaml: 'YAML', toml: 'TOML', ini: 'INI', cfg: 'Config', conf: 'Config', env: 'Env', dockerfile: 'Dockerfile',
  txt: 'Text',
};

function extOf(path: string): string {
  const base = (path.split('/').pop() || '').toLowerCase();
  if (base.startsWith('.') && !base.slice(1).includes('.')) return base.slice(1);
  const i = base.lastIndexOf('.');
  return i >= 0 ? base.slice(i + 1) : '';
}

function loaderKeyFor(path: string): string {
  const base = (path.split('/').pop() || '').toLowerCase();
  if (BY_NAME[base]) return BY_NAME[base];
  if (base.startsWith('.env')) return 'properties';
  return BY_EXT[extOf(path)] || '';
}

const cache = new Map<string, Promise<Extension>>();

/** Resolve the CodeMirror language extension for a path (loads the grammar lazily). */
export function loadLanguageFor(path: string): Promise<Extension> {
  const key = loaderKeyFor(path);
  if (!key) return Promise.resolve([]);
  let pending = cache.get(key);
  if (!pending) {
    pending = loaders[key]().catch(() => [] as Extension);
    cache.set(key, pending);
  }
  return pending;
}

export function languageLabel(path: string): string {
  const base = (path.split('/').pop() || '').toLowerCase();
  if (base === 'makefile') return 'Makefile';
  if (BY_NAME[base]) return LABELS[BY_NAME[base]] || 'Text';
  const ext = extOf(path);
  return EXT_LABELS[ext] || LABELS[loaderKeyFor(path)] || 'Text';
}
