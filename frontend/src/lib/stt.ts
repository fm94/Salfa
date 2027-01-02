/* Local dictation: microphone capture (WebAudio → 16 kHz mono PCM) and the TinyASR
   WebAssembly worker (English). Everything runs in this browser/Electron window — model
   bytes come from the local Salfa backend once and audio never leaves the device. */

import { api } from './api';

class SttEngine {
  private worker: Worker | null = null;
  private workerPromise: Promise<Worker> | null = null;
  private modelPromise: Promise<void> | null = null;
  private modelLoaded = false;
  private seq = 0;
  private generation = 0;
  private waiters = new Map<number, { resolve: (text: string) => void; reject: (err: Error) => void }>();
  private loadWaiter: { resolve: () => void; reject: (err: Error) => void } | null = null;
  private readyFail: ((err: Error) => void) | null = null;

  private failAll(err: Error) {
    for (const w of this.waiters.values()) w.reject(err);
    this.waiters.clear();
    if (this.loadWaiter) {
      const lw = this.loadWaiter;
      this.loadWaiter = null;
      lw.reject(err);
    }
    if (this.readyFail) {
      const f = this.readyFail;
      this.readyFail = null;
      f(err);
    }
  }

  private discardWorker() {
    const w = this.worker;
    this.worker = null;
    this.workerPromise = null;
    this.modelPromise = null;
    this.modelLoaded = false;
    this.loadWaiter = null;
    this.readyFail = null;
    this.waiters.clear();
    try { w?.terminate(); } catch { /* already gone */ }
  }

  private ensureWorker(): Promise<Worker> {
    if (this.workerPromise) return this.workerPromise;
    const p = new Promise<Worker>((resolve, reject) => {
      let created: Worker;
      try {
        created = new Worker('/stt/tinyasr-worker.js');
      } catch (err) {
        reject(new Error((err as Error).message || 'Could not start the speech worker.'));
        return;
      }
      this.worker = created;
      let settled = false;
      const failReady = (err: Error) => {
        if (settled) return;
        settled = true;
        reject(err);
      };
      this.readyFail = failReady;
      created.onerror = (ev) => {
        const err = new Error((ev as ErrorEvent).message || 'The speech worker failed to start.');
        this.failAll(err);
        this.discardWorker();
      };
      created.onmessage = (ev: MessageEvent) => {
        const m = ev.data || {};
        if (m.type === 'ready') {
          settled = true;
          this.readyFail = null;
          resolve(created);
          return;
        }
        if (m.type === 'loaded') {
          const lw = this.loadWaiter;
          this.loadWaiter = null;
          lw?.resolve();
          return;
        }
        if (m.type === 'result') {
          const w = this.waiters.get(m.id);
          if (w) {
            this.waiters.delete(m.id);
            w.resolve(String(m.text || ''));
          }
          return;
        }
        if (m.type === 'error') {
          const err = new Error(String(m.text || 'Speech engine error'));
          if (m.id != null) {
            const w = this.waiters.get(m.id);
            if (w) {
              this.waiters.delete(m.id);
              w.reject(err);
            }
          } else if (this.loadWaiter) {
            const lw = this.loadWaiter;
            this.loadWaiter = null;
            lw.reject(err);
          } else {
            failReady(err);
          }
        }
      };
      created.postMessage({ type: 'init' });
    });
    this.workerPromise = p;
    p.catch(() => {
      if (this.workerPromise === p) this.discardWorker();
    });
    return p;
  }

  private async ensureModel(): Promise<Worker> {
    const gen = this.generation;
    const w = await this.ensureWorker();
    if (this.modelLoaded) return w;
    if (!this.modelPromise) {
      const mp = (async () => {
        const [asr, vad] = await Promise.all([api.sttAsset('en.tzf'), api.sttAsset('silero_vad.onnx')]);
        if (gen !== this.generation) throw new Error('Dictation was turned off.');
        await new Promise<void>((resolve, reject) => {
          this.loadWaiter = { resolve, reject };
          try {
            w.postMessage({ type: 'load', asr, vad }, [asr, vad]);
          } catch (err) {
            this.loadWaiter = null;
            reject(err as Error);
          }
        });
        if (gen !== this.generation) throw new Error('Dictation was turned off.');
        this.modelLoaded = true;
      })();
      this.modelPromise = mp;
      mp.catch(() => {
        if (this.modelPromise === mp) this.modelPromise = null;
      });
    }
    await this.modelPromise;
    return w;
  }

  async prewarm(): Promise<void> {
    await this.ensureModel();
  }

  async transcribe(pcm: Float32Array): Promise<string> {
    const w = await this.ensureModel();
    const id = ++this.seq;
    return new Promise<string>((resolve, reject) => {
      this.waiters.set(id, { resolve, reject });
      try {
        w.postMessage({ type: 'transcribe', id, lang: 'en', pcm }, [pcm.buffer]);
      } catch (err) {
        this.waiters.delete(id);
        reject(err as Error);
      }
    });
  }

  unload(): void {
    this.generation++;
    this.failAll(new Error('Dictation was turned off.'));
    this.discardWorker();
  }
}

const engine = new SttEngine();

export function prewarmStt(): Promise<void> {
  return engine.prewarm();
}

export function transcribeStt(pcm: Float32Array): Promise<string> {
  return engine.transcribe(pcm);
}

export function unloadStt(): void {
  engine.unload();
}

export interface MicCapture {
  stop(): Promise<Float32Array>;
  cancel(): void;
}

export async function startMicCapture(): Promise<MicCapture> {
  if (!navigator.mediaDevices?.getUserMedia) {
    if (typeof window !== 'undefined' && window.isSecureContext === false) {
      const origin = typeof window !== 'undefined' ? window.location.origin : '';
      throw new Error(`Browsers only allow the microphone on HTTPS or localhost. This page is ${origin} (plain HTTP), so dictation is blocked — open Salfa via its https:// address (visit /tls on that server once to trust the Salfa certificate) or from the desktop app, then click the mic again.`);
    }
    throw new Error('This browser does not expose microphone capture. Open Salfa in the desktop app or a browser over HTTPS/localhost.');
  }
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
  } catch (err) {
    const name = (err as DOMException)?.name;
    if (name === 'NotAllowedError' || name === 'SecurityError') throw new Error('Microphone permission was denied.');
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') throw new Error('No microphone was found.');
    if (name === 'NotReadableError') throw new Error('The microphone is already in use by another app.');
    throw new Error((err as Error)?.message || 'Could not open the microphone.');
  }

  const ctx = new AudioContext();
  let src: MediaStreamAudioSourceNode | null = null;
  let node: AudioWorkletNode | null = null;
  try {
    await ctx.audioWorklet.addModule('/stt/pcm-worklet.js');
    src = ctx.createMediaStreamSource(stream);
    node = new AudioWorkletNode(ctx, 'salfa-pcm16k');
  } catch (err) {
    stream.getTracks().forEach((t) => t.stop());
    void ctx.close().catch(() => undefined);
    throw new Error((err as Error)?.message || 'Could not initialize microphone capture.');
  }

  const chunks: Float32Array[] = [];
  let total = 0;
  let closed = false;
  node.port.onmessage = (ev) => {
    const chunk = ev.data;
    if (closed || !(chunk instanceof Float32Array)) return;
    chunks.push(chunk.slice());
    total += chunk.length;
  };
  src.connect(node);
  if (ctx.state === 'suspended') {
    try { await ctx.resume(); } catch { /* stop() still returns whatever was captured */ }
  }

  const cleanup = () => {
    try {
      node!.port.onmessage = null;
      node!.disconnect();
      src!.disconnect();
    } catch { /* already disconnected */ }
    stream.getTracks().forEach((t) => t.stop());
    void ctx.close().catch(() => undefined);
  };

  return {
    stop: async () => {
      if (closed) return new Float32Array(0);
      closed = true;
      cleanup();
      const out = new Float32Array(total);
      let off = 0;
      for (const c of chunks) {
        out.set(c, off);
        off += c.length;
      }
      return out;
    },
    cancel: () => {
      if (closed) return;
      closed = true;
      cleanup();
      chunks.length = 0;
    },
  };
}
