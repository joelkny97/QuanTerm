import { NextRequest, NextResponse } from "next/server";
import { SESSION_COOKIE, cookieOptions } from "../../../../lib/session";

/** Sign-in for the browser: forwards to the Python API and keeps the session token in an HttpOnly cookie
 *  (JavaScript never sees it). status · login · register · forgot · reset · logout · me. */
const ACTIONS: Record<string, string[]> = { status: ["GET"], login: ["POST"], register: ["POST"], forgot: ["POST"], reset: ["POST"], logout: ["POST"], me: ["GET", "PATCH"] };
const UPSTREAM: Record<string, string> = { forgot: "password/forgot", reset: "password/reset" };

async function handle(request: NextRequest, context: { params: Promise<{ action: string }> }) {
  const { action } = await context.params;
  if (!ACTIONS[action]?.includes(request.method)) return NextResponse.json({ error: "Unknown sign-in endpoint." }, { status: 404 });
  const token = request.cookies.get(SESSION_COOKIE)?.value;
  let upstream: Response;
  try {
    const origin = new URL(process.env.QUANTERM_API_URL || "http://127.0.0.1:5001");
    upstream = await fetch(new URL(`/v1/auth/${UPSTREAM[action] ?? action}`, origin), {
      method: request.method, cache: "no-store", signal: AbortSignal.timeout(20_000),
      headers: { "Content-Type": "application/json", Accept: "application/json", "User-Agent": request.headers.get("user-agent") || "",
                 ...(token && token !== "local" ? { Authorization: `Bearer ${token}` } : {}) },
      body: request.method === "GET" ? undefined : await request.text(),
    });
  } catch {
    return NextResponse.json({ error: "Research service unavailable. Start the Python API and try again." }, { status: 503 });
  }
  const body = await upstream.json().catch(() => ({ error: "The research service returned an unreadable response." }));
  const secure = request.nextUrl.protocol === "https:" || process.env.QUANTERM_SECURE_COOKIES === "1";
  const response = NextResponse.json(body.token !== undefined ? { user: body.user, expires_at: body.expires_at } : body, { status: upstream.status });
  if ((action === "login" || (action === "register" && body.token)) && upstream.ok) {
    // With sign-in turned off on the API (QUANTERM_AUTH=off) there is no token: a marker cookie lets the page gate through.
    response.cookies.set(SESSION_COOKIE, body.token || "local", cookieOptions(secure));
  }
  if (action === "logout" || (action === "me" && upstream.status === 401)) response.cookies.set(SESSION_COOKIE, "", { ...cookieOptions(secure), maxAge: 0 });
  return response;
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
