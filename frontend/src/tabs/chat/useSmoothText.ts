/* Smooth reveal for streamed assistant text.
   Providers deliver deltas at very different granularities — sometimes 200-char chunks or a
   single burst. This hook chases the target length at a steady pace (adaptive: catches up
   within ~450 ms, never slower than ~320 chars/s) so the answer visibly streams in, while a
   slow real-time stream is shown immediately as it arrives. Timer-based (not rAF) so it also
   runs in background tabs and headless browsers. */

import { useEffect, useRef, useState } from 'react';

export function useSmoothText(target: string, active: boolean, initial = 0): { text: string; revealed: number; total: number } {
  const [shown, setShown] = useState(initial);
  const targetRef = useRef(target);
  targetRef.current = target;
  const shownRef = useRef(shown);
  shownRef.current = shown;

  useEffect(() => {
    if (!active) {
      shownRef.current = targetRef.current.length;
      setShown(targetRef.current.length);
      return;
    }
    let last = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const dt = Math.min(120, Math.max(1, now - last));
      last = now;
      const full = targetRef.current.length;
      const cur = shownRef.current;
      if (cur >= full) return;
      if (cur > full) {
        shownRef.current = full;
        setShown(full);
        return;
      }
      const backlog = full - cur;
      const rate = Math.max(0.32, backlog / 450); // chars per ms
      let next = cur + Math.max(1, Math.round(rate * dt));
      if (next > full) next = full;
      shownRef.current = next;
      setShown(next);
    }, 16);
    return () => window.clearInterval(timer);
  }, [active]);

  const n = Math.min(shown, target.length);
  return active
    ? { text: target.slice(0, n), revealed: n, total: target.length }
    : { text: target, revealed: target.length, total: target.length };
}
