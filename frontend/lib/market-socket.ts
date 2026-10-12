"use client";
import { useEffect, useSyncExternalStore } from 'react';

/** Compact tick from the stream service (see services/stream/server.py). */
export interface Tick { s: string; p: number; c?: number; cp?: number; t?: string | null; src: 'stream' | 'poll' }
export type SocketState = 'idle' | 'connecting' | 'open' | 'offline';
export interface StreamStatus { socket: SocketState; upstream: string | null }
export type StreamEvent = { type: string; [key: string]: unknown };

// Pure helpers ---------------------------------------------------------

/** Increment reference counts; returns symbols that became newly watched. */
export function addRefs(refs: Map<string, number>, symbols: readonly string[]): string[] {
  const added: string[] = [];
  for (const symbol of symbols) {
    const count = refs.get(symbol) ?? 0;
    refs.set(symbol, count + 1);
    if (count === 0) added.push(symbol);
  }
  return added;
}

/** Decrement reference counts; returns symbols no longer watched by anyone. */
export function removeRefs(refs: Map<string, number>, symbols: readonly string[]): string[] {
  const removed: string[] = [];
  for (const symbol of symbols) {
    const count = refs.get(symbol) ?? 0;
    if (count <= 1) { if (refs.delete(symbol)) removed.push(symbol); }
    else refs.set(symbol, count - 1);
  }
  return removed;
}

export function backoff(attempt: number): number {
  return Math.min(30_000, 1000 * 2 ** Math.max(0, attempt));
}

export function streamUrl(configured: string | undefined, location: { protocol: string; hostname: string }): string {
  if (configured) return configured;
  return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.hostname}:5002`;
}

// Shared connection ----------------------------------------------------

class MarketSocket {
  private ws: WebSocket | null = null;
  private refs = new Map<string, number>();
  private eventListeners = new Set<(event: StreamEvent) => void>();
  private listeners = new Set<() => void>();
  private attempt = 0;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private idle: ReturnType<typeof setTimeout> | null = null;
  readonly ticks = new Map<string, Tick>();
  version = 0;
  status: StreamStatus = { socket: 'idle', upstream: null };

  private readonly url: string;
  constructor(url: string) { this.url = url; }

  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  private emit() { this.version++; this.listeners.forEach(listener => listener()); }
  private setStatus(status: Partial<StreamStatus>) { this.status = { ...this.status, ...status }; this.emit(); }

  watch(symbols: readonly string[]): () => void {
    const added = addRefs(this.refs, symbols);
    this.ensureOpen();
    if (added.length) this.send({ op: 'sub', symbols: added });
    return () => {
      const removed = removeRefs(this.refs, symbols);
      if (removed.length) {
        removed.forEach(symbol => this.ticks.delete(symbol));
        this.send({ op: 'unsub', symbols: removed });
      }
      this.scheduleIdleClose();
    };
  }

  onEvent(listener: (event: StreamEvent) => void): () => void {
    this.eventListeners.add(listener);
    this.ensureOpen();
    return () => { this.eventListeners.delete(listener); this.scheduleIdleClose(); };
  }

  private send(message: object) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(message));
  }

  private wanted() { return this.refs.size > 0 || this.eventListeners.size > 0; }

  private scheduleIdleClose() {
    if (this.idle) clearTimeout(this.idle);
    this.idle = setTimeout(() => {
      if (this.wanted() || !this.ws) return;
      this.ws.close();
      this.ws = null;
      this.setStatus({ socket: 'idle', upstream: null });
    }, 10_000);
  }

  private ensureOpen() {
    if (this.idle) { clearTimeout(this.idle); this.idle = null; }
    if (this.ws || this.retry) return;
    this.setStatus({ socket: 'connecting' });
    let ws: WebSocket;
    try { ws = new WebSocket(this.url); }
    catch { this.reconnect(); return; }
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      this.setStatus({ socket: 'open' });
      if (this.refs.size) this.send({ op: 'sub', symbols: [...this.refs.keys()] });
    };
    ws.onmessage = event => {
      let message: StreamEvent;
      try { message = JSON.parse(String(event.data)); } catch { return; }
      if (message.type === 'ticks' && Array.isArray(message.ticks)) {
        for (const tick of message.ticks as Tick[]) if (this.refs.has(tick.s)) this.ticks.set(tick.s, tick);
        this.emit();
      } else if (message.type === 'status') {
        this.setStatus({ upstream: String(message.upstream ?? '') || null });
      } else {
        this.eventListeners.forEach(listener => listener(message));
      }
    };
    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ws = null;
      if (this.wanted()) this.reconnect();
      else this.setStatus({ socket: 'idle', upstream: null });
    };
    ws.onerror = () => ws.close();
  }

  private reconnect() {
    this.setStatus({ socket: 'offline', upstream: null });
    const delay = backoff(this.attempt++);
    this.retry = setTimeout(() => { this.retry = null; if (this.wanted()) this.ensureOpen(); }, delay);
  }
}

let shared: MarketSocket | null = null;
function socket(): MarketSocket | null {
  if (typeof window === 'undefined' || typeof WebSocket === 'undefined') return null;
  shared ??= new MarketSocket(streamUrl(process.env.NEXT_PUBLIC_QUANTERM_WS_URL, window.location));
  return shared;
}

const noop = () => () => {};

/** Live ticks for `symbols`; re-renders when any watched tick changes. Empty until the stream delivers. */
export function useLiveTicks(symbols: readonly string[]): ReadonlyMap<string, Tick> {
  const key = symbols.join(',');
  useEffect(() => {
    const list = key ? key.split(',') : [];
    return list.length ? socket()?.watch(list) : undefined;
  }, [key]);
  useSyncExternalStore(socket()?.subscribe ?? noop, () => socket()?.version ?? 0, () => 0);
  return socket()?.ticks ?? EMPTY;
}
const EMPTY: ReadonlyMap<string, Tick> = new Map();

const OFFLINE: StreamStatus = { socket: 'idle', upstream: null };
export function useStreamStatus(): StreamStatus {
  return useSyncExternalStore(socket()?.subscribe ?? noop, () => socket()?.status ?? OFFLINE, () => OFFLINE);
}

/** Non-tick events (job progress, signals). The callback should be stable or cheap to re-register. */
export function useStreamEvents(listener: (event: StreamEvent) => void, enabled = true): void {
  useEffect(() => (enabled ? socket()?.onEvent(listener) : undefined), [listener, enabled]);
}
