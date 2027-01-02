// TinyASR WebAssembly worker for Salfa dictation (single-threaded, English).
// Protocol:
//   main -> worker: {type:'init'}
//   worker -> main: {type:'ready'} | {type:'error', text}
//   main -> worker: {type:'load', asr:ArrayBuffer, vad:ArrayBuffer}
//   worker -> main: {type:'loaded'} | {type:'error', text}
//   main -> worker: {type:'transcribe', id, lang:'en', pcm:Float32Array}
//   worker -> main: {type:'result', id, text} | {type:'error', id, text}
// The model and runtime are copied from frontend/public/stt; no network beyond the local
// Salfa backend (model bytes are fetched by the page and passed in).
let x = null;
let MEM = null;
let M = 0;

const mem = () => new Uint8Array(MEM.buffer);

function str(p) {
  if (!p) return null;
  const m = mem();
  let e = p;
  while (m[e]) e++;
  return new TextDecoder().decode(m.slice(p, e));
}

function put(bytes) {
  const p = x.tinyasr_alloc(bytes.length);
  mem().set(bytes, p);
  return [p, bytes.length];
}

function cstr(s) {
  return put(new TextEncoder().encode(s + '\0'));
}

function free([p, n]) {
  x.tinyasr_dealloc(p, n);
}

async function init() {
  let bytes = null;
  for (const name of ['tinyasr-relaxed.wasm', 'tinyasr.wasm']) {
    try {
      const r = await fetch(new URL(name, self.location.href));
      if (!r.ok) continue;
      const b = await r.arrayBuffer();
      if (!WebAssembly.validate(b)) continue;
      bytes = b;
      break;
    } catch { /* try the next build */ }
  }
  if (!bytes) throw new Error('TinyASR runtime not found');
  const mod = new WebAssembly.Module(bytes);
  const ex = new WebAssembly.Instance(mod, { env: { now: () => performance.now() / 1000 } }).exports;
  x = ex;
  MEM = ex.memory;
}

function joinWords(words) {
  let out = '';
  for (let i = 0; i < words.length; i++) {
    const w = words[i] || {};
    const t = String(w.text == null ? '' : w.text);
    if (!t) continue;
    if (t === '\n' || t === '\n\n') {
      if (out && !out.endsWith('\n')) out += '\n';
      continue;
    }
    if (out && !w.join && !out.endsWith('\n')) out += ' ';
    out += t;
  }
  return out.trim();
}

function transcribe(pcm, lang) {
  if (!x || !M) throw new Error('Speech model is not loaded');
  const l = cstr(lang || 'en');
  const err = x.tinyasr_alloc(512);
  mem()[err] = 0;
  const f = x.tinyasr_file_new(M, l[0], 0, err, 512);
  const e = str(err);
  free(l);
  x.tinyasr_dealloc(err, 512);
  if (!f) throw new Error(e || 'Could not start transcription');

  const words = [];
  const drain = () => {
    for (let r; (r = x.tinyasr_file_next(f));) {
      const text = str(r);
      if (!text) continue;
      try {
        const arr = JSON.parse(text);
        if (Array.isArray(arr)) words.push(...arr);
      } catch { /* ignore malformed partial JSON */ }
    }
  };
  try {
    for (let off = 0; off < pcm.length; off += 80000) {
      const ch = pcm.subarray(off, Math.min(off + 80000, pcm.length));
      const bytes = ch.length * 4;
      const p = x.tinyasr_alloc(bytes);
      new Float32Array(MEM.buffer, p, ch.length).set(ch);
      try {
        x.tinyasr_file_push(f, p, ch.length);
      } finally {
        x.tinyasr_dealloc(p, bytes);
      }
      drain();
    }
    x.tinyasr_file_finish(f);
    drain();
  } finally {
    x.tinyasr_file_free(f);
  }
  return joinWords(words);
}

onmessage = async (ev) => {
  const m = ev.data || {};
  try {
    if (m.type === 'init') {
      await init();
      postMessage({ type: 'ready' });
    } else if (m.type === 'load') {
      if (!x) throw new Error('Speech runtime is not initialized');
      if (M) {
        postMessage({ type: 'loaded' });
        return;
      }
      const a = put(new Uint8Array(m.asr));
      const v = put(new Uint8Array(m.vad));
      const err = x.tinyasr_alloc(256);
      mem()[err] = 0;
      const ptr = x.tinyasr_load(a[0], a[1], v[0], v[1], err, 256);
      const e = str(err);
      x.tinyasr_dealloc(err, 256);
      free(a);
      free(v);
      if (!ptr) throw new Error(e || 'Could not load the speech model');
      M = ptr;
      postMessage({ type: 'loaded' });
    } else if (m.type === 'transcribe') {
      const text = transcribe(m.pcm instanceof Float32Array ? m.pcm : Float32Array.from(m.pcm || []), m.lang || 'en');
      postMessage({ type: 'result', id: m.id, text });
    }
  } catch (err) {
    postMessage({ type: 'error', id: m && m.id != null ? m.id : undefined, text: String((err && err.message) || err) });
  }
};
