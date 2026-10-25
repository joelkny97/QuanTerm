import { isPublicPage } from "./session";

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  // Headers are case-insensitive: a caller's own content type replaces the default instead of being sent twice.
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const response = await fetch(`/api/${path}`, { ...options, headers, cache: "no-store" });
  let body;
  try { body = await response.json(); }
  catch { throw new Error("The research service returned an unreadable response. Try again."); }
  if (response.status === 401 && typeof window !== "undefined") signIn();
  if (!response.ok) throw new Error(body.error || `Request failed (${response.status}).`);
  return body as T;
}

export function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const stop = () => { clearTimeout(timer); signal.removeEventListener("abort", stop); reject(new DOMException("Aborted", "AbortError")); };
    const timer = setTimeout(() => { signal.removeEventListener("abort", stop); resolve(); }, ms);
    signal.addEventListener("abort", stop, { once: true });
    if (signal.aborted) stop();
  });
}

/** Session expired or signed out: go to the sign-in page and come back here afterwards (public pages stay where they are). */
export function signIn() {
  const { pathname, search } = window.location;
  if (isPublicPage(pathname)) return;
  window.location.assign(`/login?next=${encodeURIComponent(pathname + search)}`);
}
