// Captures the microphone at the device's native rate and resamples it to 16 kHz mono,
// posting 40 ms Float32 chunks (640 samples) back to the page — the format TinyASR expects.
// Same 3-tap / linear resampling as TinyASR's official web demo, run at the device rate so
// 48 kHz microphones don't go silent (a 16 kHz AudioContext does on some setups).
class SalfaPcm16k extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.time = 0;
    this.prev = 0;
    this.quot = 0;
    this.out = [];
  }

  process(inputs) {
    const c = inputs[0][0];
    if (!c) return true;
    const r = this.ratio;
    const n = c.length;
    const x = new Float32Array(n);
    for (let j = 0; j < n; j++) {
      const a = j > 0 ? c[j - 1] : this.prev;
      const b = c[j];
      const d = j + 1 < n ? c[j + 1] : c[j];
      x[j] = r >= 2 ? (a + b + d) / 3 : b;
    }
    let t = this.time;
    while (t < n - 1) {
      const k = Math.floor(t);
      const f = t - k;
      const a = k < 0 ? this.quot : x[k];
      this.out.push(a + (x[k + 1] - a) * f);
      t += r;
    }
    this.time = t - n;
    this.prev = c[n - 1];
    this.quot = x[n - 1];
    if (this.out.length >= 640) {
      const o = Float32Array.from(this.out.slice(0, this.out.length - (this.out.length % 640)));
      this.out = this.out.slice(o.length);
      this.port.postMessage(o, [o.buffer]);
    }
    return true;
  }
}

registerProcessor('salfa-pcm16k', SalfaPcm16k);
