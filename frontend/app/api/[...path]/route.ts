import { NextRequest } from "next/server";
import { authorization } from "../../../lib/session";

const id = '[a-f0-9]{32}';
const formats = '(csv|json|jsonl|parquet|sqlite)';
const symbol = '\\^?[A-Za-z0-9][A-Za-z0-9.\\-]{0,19}(=[XFxf])?';
const getRoutes = new RegExp(`^(v1/sdk/strategies|v1/forecasts|v1/forecasts/catalog|v1/forecasts/${id}|v1/ml/catalog|v1/ml/models|v1/ml/models/${id}|v1/connectors|v1/research/blocks|v1/research/jobs/${id}|v1/research/sessions|v1/research/sessions/${id}|v1/portfolio/summary|v1/markets/(universe|overview|sessions)|v1/instruments/${symbol}|v1/job-activity|v1/workers|v1/paper-runs|v1/paper-jobs/${id}|v1/paper-runs/${id}|v1/portfolio-books/${id}/backtests|v1/live-sessions/${id}|v1/portfolio-books|v1/portfolio-books/${id}|health|v1/strategies/${id}|v1/strategies|v1/jobs|v1/jobs/${id}|v1/runs/${id}|v1/sources|v1/watchlist|v1/datasets|v1/datasets/${id}|v1/datasets/${id}/export/${formats}|v1/reports|v1/books|v1/books/(portfolios|orderbooks)/${id}|v1/runs/${id}/tables/(inputs|signals|fills|snapshots)/${formats}|v1/fundamentals/catalog|v1/fundamentals/${symbol}|v1/fundamentals/${symbol}/daily|v1/events/${symbol}|v1/data/cache|v1/data/baskets|v1/data/baskets/sic|v1/data/baskets/([a-z0-9_]{2,40}|sic:[0-9]{3,4})|v1/data/bulk|v1/data/bulk/feeds|v1/data/bulk/${id}|v1/data/bulk/${id}/download|v1/notebooks|v1/notebooks/catalog|v1/notebooks/runtimes|v1/notebooks/${id}|v1/notebooks/${id}/ipynb|v1/notebooks/tasks/${id}|v1/notebooks/runtimes/(local|${id})/files|v1/signals|v1/signals/armed|v1/research/portfolio/catalog|v1/research/frontier/catalog|v1/options/${symbol}/metrics|v1/news/catalog|v1/news/market|v1/news/${symbol}|v1/news/${symbol}/flow|v1/autoquant/(catalog|runs|candidates|sweeps|knowledge|knowledge/map)|v1/autoquant/(runs|candidates|sweeps)/${id}|v1/llm/status|v1/llm/threads|v1/llm/threads/${id}|v1/llm/search|v1/llm/jobs/${id}|v1/auth/users|v1/auth/roles|v1/data-sources|v1/llm/analyses/${id}|v1/llm/references|v1/balance-sheets|v1/balance-sheets/catalog|v1/balance-sheets/${id}|v1/balance-sheets/${id}/snapshots|v1/universe/(catalog|schema|stats|search|resolve)|v1/universe/jobs/${id}|v1/universe/relationship/[a-f0-9]{16}|v1/universe/(entity|graph|supply-chain)/([a-z]+:)?[A-Za-z0-9^=.:#'\-]{1,120})$`);
const postRoutes = /^(v1\/sdk\/(reload|check|evaluate|to-strategy)|v1\/forecasts|v1\/ml\/train|v1\/ml\/models\/[a-f0-9]{32}\/(predict|to-strategy)|v1\/connectors\/(url|upload|fred|crypto)|v1\/research\/(evaluate|stats|sessions)|v1\/research\/sessions\/[a-f0-9]{32}\/to-strategy|v1\/research\/jobs\/[a-f0-9]{32}\/cancel|v1\/(jobs|paper-jobs)\/[a-f0-9]{32}\/cancel|v1\/strategies|v1\/live-sessions|v1\/live-sessions\/[a-f0-9]{32}\/stop|v1\/portfolio-books|v1\/portfolio-books\/[a-f0-9]{32}\/(backtests|instruments|orders|fills|cancel|marks|live-marks)|v1\/risk\/(kelly|tail-risk|position-size|volatility-target|portfolio|minimum-variance)|v1\/backtests\/jobs|v1\/data\/(history|live|quotes|options|import|actions)|v1\/data\/bulk|v1\/data\/bulk\/[a-f0-9]{32}\/cancel|v1\/notebooks|v1\/notebooks\/runtimes|v1\/notebooks\/runtimes\/(local|[a-f0-9]{32})\/(connect|disconnect|interrupt|restart|training-set|import-model)|v1\/notebooks\/[a-f0-9]{32}\/run|v1\/auth\/users|v1\/data-sources\/[a-z_]{2,40}\/test|v1\/events\/study|v1\/research\/(portfolio|frontier)|v1\/signals\/armed|v1\/signals\/armed\/[a-f0-9]{32}\/run|v1\/watchlist|v1\/datasets|v1\/portfolios|v1\/universe\/(build|query)|v1\/autoquant\/(runs|sweeps|knowledge\/sync)|v1\/autoquant\/runs\/[a-f0-9]{32}\/cancel|v1\/autoquant\/candidates\/[a-f0-9]{32}\/promote|v1\/autoquant\/sweeps\/[a-f0-9]{32}\/run|v1\/llm\/(analyze|chat|ingest)|v1\/llm\/analyses\/[a-f0-9]{32}\/feedback|v1\/llm\/threads|v1\/llm\/threads\/[a-f0-9]{32}\/(messages|resume)|v1\/llm\/threads\/[a-f0-9]{32}\/turns\/[a-f0-9]{32}\/feedback|v1\/balance-sheets|v1\/balance-sheets\/[a-f0-9]{32}\/(items|snapshots))$/;

const editRoutes = new RegExp(`^v1/forecasts/${id}$|^v1/ml/models/${id}$|^v1/research/sessions/${id}$|^v1/portfolio-books/${id}/(instruments|orders)/${id}$|^v1/(strategies|datasets|portfolio-books|runs|paper-runs)/${id}$|^v1/books/(portfolios|orderbooks)/${id}$|^v1/data/cache$|^v1/signals/armed/${id}$|^v1/balance-sheets/${id}$|^v1/notebooks/${id}$|^v1/auth/users/${id}$|^v1/llm/threads/${id}$|^v1/autoquant/sweeps/${id}$|^v1/data-sources/[a-z_]{2,40}$|^v1/auth/users/${id}/data$|^v1/notebooks/runtimes/${id}$|^v1/balance-sheets/${id}/items/${id}$`);

async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  const route = path.join("/");
  const allowed = request.method === "GET" ? getRoutes : request.method === "POST" ? postRoutes : editRoutes;
  if (!allowed.test(route)) return Response.json({ error: "Unknown research endpoint." }, { status: 404 });
  try {
    const origin = new URL(process.env.QUANTERM_API_URL || "http://127.0.0.1:5001");
    if (!["http:", "https:"].includes(origin.protocol)) throw new Error("Invalid API URL");
    let body: ArrayBuffer | undefined;
    if (["POST", "PATCH", "PUT"].includes(request.method)) {
      if (Number(request.headers.get("content-length") || 0) > 1_000_000) {
        return Response.json({ error: "Data is too large. Use at most 2,000 bars and a file under 900 KB." }, { status: 413 });
      }
      body = await request.arrayBuffer();
      if (body.byteLength > 1_000_000) {
        return Response.json({ error: "Request exceeds the 1 MB limit." }, { status: 413 });
      }
    }
    const target = new URL(`/${route}`, origin);
    target.search = request.nextUrl.search;
    // Assistant chat runs a tool-calling loop against the LLM endpoint and can exceed the default 60s; a streamed
    // conversation turn on a local CPU model can take several minutes (the stream sends a heartbeat meanwhile).
    const timeout = /^v1\/llm\/threads\/[a-f0-9]{32}\/(messages|resume)$/.test(route) ? 600_000 : route.startsWith("v1/llm/") ? 180_000 : 60_000;
    const upstream = await fetch(target, {
      method: request.method,
      headers: { "Content-Type": request.headers.get("content-type") || "application/json", Accept: "application/json", ...authorization(request) },
      body, cache: "no-store", signal: AbortSignal.timeout(timeout),
    });
    return new Response(upstream.body, {
      status: upstream.status,
      headers: {
        "Content-Type": upstream.headers.get("content-type") || "application/json",
        "Cache-Control": "no-store",
        ...(upstream.headers.has("content-disposition") ? { "Content-Disposition": upstream.headers.get("content-disposition")! } : {}),
        ...(upstream.headers.has("retry-after") ? { "Retry-After": upstream.headers.get("retry-after")! } : {}),
      },
    });
  } catch {
    return Response.json({ error: "Research service unavailable. Start the Python API and try again." }, { status: 503 });
  }
}

export const GET = forward;
export const POST = forward;

export const PATCH = forward;
export const PUT = forward;
export const DELETE = forward;
