import type { MarketRow } from "./types.ts";

export const SAMPLE_CSV = `symbol,timestamp,open,high,low,close,volume
DEMO,2026-01-05,100,102,99,101,1000
DEMO,2026-01-06,102,104,101,103,1200
DEMO,2026-01-07,104,107,103,106,1300
DEMO,2026-01-08,107,109,105,108,1400
DEMO,2026-01-09,108,109,100,101,1500
DEMO,2026-01-12,100,102,95,96,1600`;

function csvRecords(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [], cell = "", quoted = false, closed = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (char === '"') { quoted = false; closed = true; }
      else cell += char;
    } else if (char === '"' && cell === "" && !closed) quoted = true;
    else if (char === ",") { row.push(cell.trim()); cell = ""; closed = false; }
    else if (char === "\n" || char === "\r") {
      if (char === "\r" && text[i + 1] === "\n") i++;
      row.push(cell.trim()); if (row.some(Boolean)) rows.push(row);
      row = []; cell = ""; closed = false;
    } else {
      if (char === '"' || (closed && char.trim())) throw new Error("Malformed quoted CSV field.");
      if (!closed) cell += char;
    }
  }
  if (quoted) throw new Error("CSV has an unclosed quoted field.");
  row.push(cell.trim()); if (row.some(Boolean)) rows.push(row);
  return rows;
}

export function parseMarketData(text: string): MarketRow[] {
  if (new TextEncoder().encode(text).length > 900_000) throw new Error("Use a data file under 900 KB.");
  const trimmed = text.replace(/^\uFEFF/, "").trim();
  let records: unknown;
  if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
    try {
      const parsed = JSON.parse(trimmed);
      records = Array.isArray(parsed) ? parsed : parsed.rows ?? parsed.inputs;
    } catch { throw new Error("Data is not valid JSON."); }
  } else {
    const [header, ...rows] = csvRecords(trimmed);
    if (!header) throw new Error("Add CSV or JSON market data first.");
    const keys = header.map(key => key.toLowerCase());
    if (new Set(keys).size !== keys.length || keys.some(key => !key || ["__proto__", "constructor", "prototype"].includes(key))) {
      throw new Error("CSV headers must be unique, nonempty field names.");
    }
    records = rows.map((row, index) => {
      if (row.length !== keys.length) throw new Error(`CSV row ${index + 2} has the wrong number of fields.`);
      return Object.fromEntries(keys.map((key, i) => [key, row[i]]));
    });
  }
  if (!Array.isArray(records) || !records.length || records.length > 2000) throw new Error("Provide between 1 and 2,000 OHLCV rows.");
  return records.map((value, index) => {
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(`Row ${index + 1} must be an object.`);
    const row: MarketRow = { ...value };
    for (const key of ["open", "high", "low", "close", "volume"]) {
      const cell = row[key];
      if (cell === "" || cell === null || cell === undefined || !["string", "number"].includes(typeof cell) || !Number.isFinite(Number(cell))) {
        throw new Error(`Row ${index + 1} needs a numeric ${key}.`);
      }
      row[key] = Number(cell);
    }
    if (!row.timestamp && !row.date && !row.session_date && !row.close_time) throw new Error(`Row ${index + 1} needs a date or timestamp.`);
    return row;
  });
}
