/* Markdown renderer with GFM tables/task lists and highlight.js code blocks.
   While `streaming` is set, content is split into block-level pieces: finished blocks are
   memoised (so they are not re-parsed on every reveal tick) and only the growing tail
   re-renders; a code fence in progress stays plain until its closing fence arrives. */

import { memo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';

const REMARK = [remarkGfm];
const REHYPE: any = [[rehypeHighlight, { detect: false, ignoreMissing: true }]];

function mdComponents() {
  return {
    a: ({ node, ...props }: any) => <a {...props} target="_blank" rel="noreferrer noopener" />,
  };
}

/* Rich renderer for a finished piece of markdown (syntax highlighting on). */
const RichMarkdown = memo(function RichMarkdown({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={REMARK} rehypePlugins={REHYPE} components={mdComponents()}>
      {text}
    </ReactMarkdown>
  );
});

/* Lightweight renderer for the still-growing block (no highlight.js pass). */
const PlainMarkdown = memo(function PlainMarkdown({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={REMARK} components={mdComponents()}>
      {text}
    </ReactMarkdown>
  );
});

interface Block { kind: 'md' | 'code'; text: string; lang: string; closed: boolean }

/** Split markdown source into paragraph / fenced-code blocks (append-friendly). */
export function splitStreamBlocks(src: string): Block[] {
  const lines = src.split('\n');
  const blocks: Block[] = [];
  let buf: string[] = [];
  const flush = () => {
    if (!buf.length) return;
    const t = buf.join('\n');
    buf = [];
    if (t.trim()) blocks.push({ kind: 'md', text: t, lang: '', closed: true });
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = /^```([\w+#.-]*)\s*$/.exec(line.trim());
    if (fence) {
      flush();
      const lang = fence[1] || '';
      const body: string[] = [];
      i += 1;
      let closed = false;
      while (i < lines.length) {
        if (/^```\s*$/.test(lines[i].trim())) { closed = true; i += 1; break; }
        body.push(lines[i]);
        i += 1;
      }
      blocks.push({ kind: 'code', text: body.join('\n'), lang, closed });
      continue;
    }
    if (!line.trim()) {
      flush();
      i += 1;
      continue;
    }
    buf.push(line);
    i += 1;
  }
  flush();
  return blocks;
}

const StreamBlock = memo(function StreamBlock({ kind, text, lang, closed }: Block) {
  if (kind === 'md') return <PlainMarkdown text={text} />;
  if (closed) return <RichMarkdown text={`\`\`\`${lang}\n${text}\n\`\`\``} />;
  // fence still being streamed → plain <pre> (uses the same .md pre styles)
  return (
    <pre className="md-pre--stream">
      <code>{text}</code>
    </pre>
  );
});

export function Markdown({ text, streaming }: { text: string; streaming?: boolean }) {
  if (!streaming) {
    return (
      <div className="md">
        <RichMarkdown text={text} />
      </div>
    );
  }
  const blocks = splitStreamBlocks(text);
  return (
    <div className="md md--streaming">
      {blocks.map((b, i) => (
        <StreamBlock key={i} kind={b.kind} text={b.text} lang={b.lang} closed={b.closed} />
      ))}
    </div>
  );
}

export default Markdown;
