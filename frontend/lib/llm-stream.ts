import { signIn } from './api';
import { parseSse, type StreamEvent } from './llm';

/** POSTs to a streaming assistant route and calls ``onEvent`` for every Server-Sent Event until the stream ends. */
export async function streamTurn(path: string, body: unknown, onEvent: (event: StreamEvent) => void, signal?: AbortSignal): Promise<void> {
  const response = await fetch(`/api/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body), cache: 'no-store', signal });
  if (!response.ok || !response.body) {
    if (response.status === 401) signIn();
    let message = `Request failed (${response.status}).`;
    try { message = (await response.json()).error || message; } catch { /* not JSON */ }
    throw new Error(message);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const parsed = parseSse(buffer + decoder.decode(value, { stream: true }));
    buffer = parsed.rest;
    parsed.events.forEach(onEvent);
  }
  parseSse(buffer + decoder.decode() + '\n\n').events.forEach(onEvent);
}
