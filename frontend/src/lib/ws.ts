/* WebSocket client with auto-reconnect for the live event stream. */

import { getApiBase, getToken } from './api';
import type { WsEvent } from './types';

export interface WsHandle {
  close(): void;
}

function wsUrl(): string {
  const base = getApiBase();
  const u = new URL(base);
  const proto = u.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${u.host}/ws`;
}

function openSocket(url: string, token: string): WebSocket {
  // Prefer WebSocket subprotocols so the token stays out of URLs/access logs. Tokens with
  // characters outside the RFC 6455 token grammar make the constructor throw → query fallback.
  try {
    return new WebSocket(url, ['salfa', token]);
  } catch {
    return new WebSocket(`${url}?token=${encodeURIComponent(token)}`);
  }
}

export function connectWs(onEvent: (ev: WsEvent) => void, onStatus: (open: boolean) => void): WsHandle {
  let closed = false;
  let ws: WebSocket | null = null;
  let attempt = 0;
  let timer: number | undefined;
  let firstOpen = true;

  const schedule = () => {
    if (closed) return;
    const delay = Math.min(5000, 400 * Math.pow(1.6, attempt++));
    timer = window.setTimeout(open, delay);
  };

  const open = () => {
    if (closed) return;
    try {
      ws = openSocket(wsUrl(), getToken());
    } catch {
      schedule();
      return;
    }
    ws.onopen = () => {
      attempt = 0;
      onStatus(true);
      if (!firstOpen) onEvent({ id: null, task_id: null, type: '__reconnected', payload: null, ts: Date.now() / 1000 });
      firstOpen = false;
    };
    ws.onmessage = (e) => {
      try {
        const ev = JSON.parse(e.data) as WsEvent;
        if (ev.type === 'hello' || ev.type === 'heartbeat') return;
        onEvent(ev);
      } catch {
        /* ignore malformed frames */
      }
    };
    ws.onclose = () => {
      onStatus(false);
      schedule();
    };
    ws.onerror = () => {
      try {
        ws?.close();
      } catch {
        /* noop */
      }
    };
  };

  open();
  return {
    close() {
      closed = true;
      window.clearTimeout(timer);
      try {
        ws?.close();
      } catch {
        /* noop */
      }
    },
  };
}
