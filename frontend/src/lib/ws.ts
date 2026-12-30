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
  // Keep a reverse-proxy path prefix in the backend URL (e.g. https://host/salfa -> /salfa/ws).
  const prefix = u.pathname.replace(/\/+$/, '');
  return `${proto}//${u.host}${prefix}/ws`;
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
    let sock: WebSocket;
    try {
      sock = openSocket(wsUrl(), getToken());
    } catch {
      schedule();
      return;
    }
    ws = sock;
    sock.onopen = () => {
      if (closed || ws !== sock) return;
      attempt = 0;
      onStatus(true);
      if (!firstOpen) onEvent({ id: null, task_id: null, type: '__reconnected', payload: null, ts: Date.now() / 1000 });
      firstOpen = false;
    };
    sock.onmessage = (e) => {
      if (closed || ws !== sock) return;
      try {
        const ev = JSON.parse(e.data) as WsEvent;
        if (ev.type === 'hello' || ev.type === 'heartbeat') return;
        onEvent(ev);
      } catch {
        /* ignore malformed frames */
      }
    };
    sock.onclose = () => {
      // A close() from us (server switch / reload) must never mark the *new* connection closed —
      // this was leaving the sidebar chip stuck on "Reconnecting…" after switching servers.
      if (closed || ws !== sock) return;
      ws = null;
      onStatus(false);
      schedule();
    };
    sock.onerror = () => {
      try {
        sock.close();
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
      const sock = ws;
      ws = null;
      if (sock) {
        sock.onopen = null;
        sock.onmessage = null;
        sock.onclose = null;
        sock.onerror = null;
        try {
          sock.close();
        } catch {
          /* noop */
        }
      }
    },
  };
}
