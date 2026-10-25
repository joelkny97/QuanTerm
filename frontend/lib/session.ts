/** Session cookie and the pages that stay public. Shared by the auth routes, the API proxies and the page gate (proxy.ts). */
import type { NextRequest } from 'next/server';

export const SESSION_COOKIE = 'qt_session';
export const SESSION_DAYS = 14;
/** Signed-out visitors can only see the market home page and the sign-in page. */
export const PUBLIC_PAGES = ['/', '/login', '/reset-password'];

export const isPublicPage = (path: string) => PUBLIC_PAGES.includes(path);

/** Where to go after signing in: only same-site paths, never back to the sign-in page. */
export function safeNext(value: string | null | undefined): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/login') || value.startsWith('/reset-password') || value.startsWith('/api')) return '/';
  return value;
}

export function cookieOptions(secure: boolean) {
  return { httpOnly: true, sameSite: 'lax' as const, secure, path: '/', maxAge: SESSION_DAYS * 24 * 60 * 60 };
}

/** "Ada Lovelace" → "AL"; "ada" → "AD". */
export function initials(name: string): string {
  const words = name.trim().split(/[\s._-]+/).filter(Boolean);
  if (!words.length) return '?';
  return (words.length > 1 ? words[0][0] + words[words.length - 1][0] : words[0].slice(0, 2)).toUpperCase();
}

/** A stable hue per username for the avatar. */
export function avatarHue(name: string): number {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) % 360;
  return hash;
}

export interface User {
  id: string; username: string; display_name: string; email: string | null; role: 'admin' | 'developer' | 'researcher' | 'analyst';
  is_active: boolean; permissions: string[]; created_at?: string; last_login_at?: string | null; data?: Record<string, number>; reset_requested_at?: string | null;
}
export interface AuthStatus {
  enabled: boolean; user: User | null;
  signup?: 'open' | 'approval' | 'off'; signup_roles?: { name: User['role']; description: string }[];
}
export const can = (user: User | null | undefined, permission: string) => !!user?.permissions.includes(permission);

/** The signed-in user's session from the HttpOnly cookie, as the API's Authorization header (none when signed out or in single-user mode). */
export function authorization(request: NextRequest): Record<string, string> {
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  return token && token !== 'local' ? { Authorization: `Bearer ${token}` } : {};
}
