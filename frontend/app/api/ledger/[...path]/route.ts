import type { NextRequest } from "next/server";
import { authorization } from "../../../../lib/session";

/** Proxy to the ledger microservice (statement and transaction ingestion). Uploads pass through as multipart. */
const id = "[a-f0-9]{24,32}";
const sheet = `v1/ledger/sheets/${id}`;
const routes: Record<string, RegExp> = {
  GET: new RegExp(`^(health|v1/ledger/catalog|${sheet}/(documents|accounts|transactions|summary|proposals|rules))$`),
  POST: new RegExp(`^(${sheet}/documents|${sheet}/rules|${sheet}/proposals/apply|${sheet}/proposals/${id}/(apply|dismiss))$`),
  PATCH: new RegExp(`^${sheet}/transactions/${id}$`),
  DELETE: new RegExp(`^(${sheet}|${sheet}/documents/${id}|${sheet}/rules/${id})$`),
};
const LIMIT = 20_000_000;

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const route = (await context.params).path.join("/");
  if (!routes[request.method]?.test(route)) return Response.json({ error: "Unknown ledger endpoint." }, { status: 404 });
  if (Number(request.headers.get("content-length") || 0) > LIMIT) return Response.json({ error: "Upload too large: at most 20 MB per request." }, { status: 413 });
  try {
    const origin = new URL(process.env.QUANTERM_LEDGER_URL || "http://127.0.0.1:5004");
    if (!["http:", "https:"].includes(origin.protocol)) throw new Error("Invalid ledger URL");
    const body = ["POST", "PATCH"].includes(request.method) ? await request.arrayBuffer() : undefined;
    if (body && body.byteLength > LIMIT) return Response.json({ error: "Upload too large: at most 20 MB per request." }, { status: 413 });
    const target = new URL(`/${route}`, origin);
    target.search = request.nextUrl.search;
    const upstream = await fetch(target, {
      method: request.method, body, cache: "no-store", signal: AbortSignal.timeout(120_000),
      headers: { "Content-Type": request.headers.get("content-type") || "application/json", Accept: "application/json", ...authorization(request) },
    });
    return new Response(upstream.body, { status: upstream.status, headers: { "Content-Type": upstream.headers.get("content-type") || "application/json", "Cache-Control": "no-store" } });
  } catch {
    return Response.json({ error: "The ledger service is not running. Start it with: python -m services.ledger", unavailable: true }, { status: 503 });
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const DELETE = forward;
