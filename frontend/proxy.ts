import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { SESSION_COOKIE, isPublicPage } from "./lib/session";

/** Page gate: every page except the market home page and sign-in needs a session cookie. The API checks the session
 *  itself on every call, so an expired cookie still ends at the sign-in page (lib/api.ts redirects on 401). */
export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  // The Flask-Admin console is served from the API on this origin, so the session cookie reaches it; Flask checks the role.
  if (pathname === "/admin" || pathname.startsWith("/admin/")) {
    if (!pathname.startsWith("/admin/static/") && !request.cookies.get(SESSION_COOKIE)?.value) return toLogin(request);
    return NextResponse.rewrite(new URL(`${pathname}${search}`, apiOrigin()));
  }
  // Trailing-slash redirects are off for the console (Flask-Admin URLs end in "/"); keep them for app pages.
  if (pathname.length > 1 && pathname.endsWith("/")) return NextResponse.redirect(new URL(`${pathname.replace(/\/+$/, "")}${search}`, request.url), 308);
  if (isPublicPage(pathname) || request.cookies.get(SESSION_COOKIE)?.value) return NextResponse.next();
  return toLogin(request);
}

function toLogin(request: NextRequest) {
  const login = new URL("/login", request.url);
  login.searchParams.set("next", `${request.nextUrl.pathname}${request.nextUrl.search}`);
  return NextResponse.redirect(login);
}

function apiOrigin() {
  const origin = new URL(process.env.QUANTERM_API_URL || "http://127.0.0.1:5001");
  if (!["http:", "https:"].includes(origin.protocol)) throw new Error("Invalid API URL");
  return origin;
}

export const config = {
  // Pages only: API routes answer 401 themselves, and static files must always load.
  // Plus the admin console, including its own static files.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico|css|js|map|txt)$).*)", "/admin/:path*"],
};
