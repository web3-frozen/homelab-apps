import { MarketError, positive } from "./data.ts";

export type PoeSnapshot = {
  at: number;
  league: string;
  exalted: number;
  chaos: number;
};

export type PoeCache = {
  data: PoeSnapshot;
  leagueEtag?: string;
  quoteEtag?: string;
};

const leaguesUrl = "https://poe.ninja/poe2/api/economy/leagues";
const overviewUrl =
  "https://poe.ninja/poe2/api/economy/exchange/current/overview";
const userAgent = "HK-GameWatch/1.0 (hourly market dashboard)";
const timeout = 12000;
const maxBody = 524288;
const maxLeague = 128;
const maxEtag = 256;
const invalidLeagues = "POE Ninja 聯盟資料格式異常";
const invalidQuote = "POE Ninja 匯率資料格式異常";
const badCache = "POE Ninja 收到無有效快取的 304 回應";

type Fetched = { status: 200; body: string; etag?: string } | {
  status: 304;
  etag?: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasControl(value: string): boolean {
  for (let i = 0; i < value.length; i++) {
    const code = value.charCodeAt(i);
    if (code <= 0x1f || code === 0x7f) return true;
  }
  return false;
}

function cleanEtag(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed.length > 0 && trimmed.length <= maxEtag &&
      !hasControl(trimmed)
    ? trimmed
    : undefined;
}

function cleanLeague(value: unknown): string | undefined {
  return typeof value === "string" && value.length > 0 &&
      value.length <= maxLeague && value.trim() === value &&
      /^[a-zA-Z0-9 '’-]{1,128}$/u.test(value)
    ? value
    : undefined;
}

function usable(previous: PoeCache | undefined): PoeCache | undefined {
  if (!previous || typeof previous !== "object") return undefined;
  const data = previous.data;
  if (
    !data || typeof data !== "object" ||
    !Number.isFinite(data.at) || data.at < 0 ||
    cleanLeague(data.league) === undefined ||
    !positive(data.exalted) || !positive(data.chaos)
  ) return undefined;
  return previous;
}

function decode(body: string): unknown {
  try {
    return JSON.parse(body);
  } catch {
    throw new MarketError("POE Ninja 回應並非合法 JSON");
  }
}

function parseLeagues(body: string): string {
  const data = decode(body);
  if (!Array.isArray(data) || data.length === 0 || !isRecord(data[0])) {
    throw new MarketError(invalidLeagues);
  }
  const league = cleanLeague(data[0].id);
  if (league === undefined) throw new MarketError(invalidLeagues);
  return league;
}

function parseQuote(body: string): { exalted: number; chaos: number } {
  const data = decode(body);
  if (
    !isRecord(data) || !isRecord(data.core) ||
    data.core.primary !== "divine" || !Array.isArray(data.lines)
  ) throw new MarketError(invalidQuote);
  const wanted = new Map<string, number>();
  for (const line of data.lines) {
    if (
      !isRecord(line) || line.id !== "divine" &&
        line.id !== "exalted" && line.id !== "chaos"
    ) continue;
    if (wanted.has(line.id) || !positive(line.primaryValue)) {
      throw new MarketError(invalidQuote);
    }
    wanted.set(line.id, line.primaryValue);
  }
  const divine = wanted.get("divine");
  const exalted = wanted.get("exalted");
  const chaos = wanted.get("chaos");
  if (divine === undefined || exalted === undefined || chaos === undefined) {
    throw new MarketError(invalidQuote);
  }
  const perDivine = { exalted: divine / exalted, chaos: divine / chaos };
  if (!positive(perDivine.exalted) || !positive(perDivine.chaos)) {
    throw new MarketError(invalidQuote);
  }
  return perDivine;
}

async function readBounded(response: Response): Promise<string> {
  if (!response.body) throw new MarketError("POE Ninja 回應格式異常");
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let body = "", length = 0;
  for await (const part of response.body) {
    length += part.byteLength;
    if (length > maxBody) throw new MarketError("POE Ninja 回應過大");
    body += decoder.decode(part, { stream: true });
  }
  return body + decoder.decode();
}

async function request(
  url: string,
  send: typeof fetch,
  conditional?: string,
): Promise<Fetched> {
  const headers: Record<string, string> = {
    "User-Agent": userAgent,
    "Accept": "application/json",
  };
  if (conditional !== undefined) headers["If-None-Match"] = conditional;
  let response: Response;
  try {
    response = await send(url, {
      method: "GET",
      headers,
      redirect: "error",
      credentials: "omit",
      signal: AbortSignal.timeout(timeout),
    });
  } catch {
    throw new MarketError("POE Ninja 連線失敗");
  }
  const etag = cleanEtag(response.headers.get("etag"));
  if (response.status === 304) {
    await response.body?.cancel();
    return { status: 304, etag };
  }
  if (response.status !== 200) {
    await response.body?.cancel();
    throw new MarketError("POE Ninja HTTP " + response.status);
  }
  return { status: 200, body: await readBounded(response), etag };
}

export async function fetchPoe(
  previous?: PoeCache,
  send: typeof fetch = fetch,
  timestamp: () => number = Date.now,
): Promise<PoeCache> {
  try {
    const cached = usable(previous);
    const priorLeagueEtag = cached ? cleanEtag(cached.leagueEtag) : undefined;
    const leagues = await request(leaguesUrl, send, priorLeagueEtag);
    let league: string;
    let leagueEtag: string | undefined;
    if (leagues.status === 304) {
      if (!cached || priorLeagueEtag === undefined) {
        throw new MarketError(badCache);
      }
      league = cached.data.league;
      leagueEtag = leagues.etag ?? priorLeagueEtag;
    } else {
      league = parseLeagues(leagues.body);
      leagueEtag = leagues.etag;
    }

    const sameLeague = cached !== undefined && cached.data.league === league;
    const priorQuoteEtag = sameLeague ? cleanEtag(cached.quoteEtag) : undefined;
    const overview = await request(
      overviewUrl + "?league=" + encodeURIComponent(league) +
        "&type=Currency",
      send,
      priorQuoteEtag,
    );
    let quote: { exalted: number; chaos: number };
    let quoteEtag: string | undefined;
    if (overview.status === 304) {
      if (
        !sameLeague || !cached || priorQuoteEtag === undefined
      ) throw new MarketError(badCache);
      quote = { exalted: cached.data.exalted, chaos: cached.data.chaos };
      quoteEtag = overview.etag ?? priorQuoteEtag;
    } else {
      quote = parseQuote(overview.body);
      quoteEtag = overview.etag;
    }

    const at = timestamp();
    if (!Number.isFinite(at) || at < 0) {
      throw new MarketError("POE Ninja 更新時間異常");
    }
    return {
      data: { at, league, exalted: quote.exalted, chaos: quote.chaos },
      ...(leagueEtag === undefined ? {} : { leagueEtag }),
      ...(quoteEtag === undefined ? {} : { quoteEtag }),
    };
  } catch (e) {
    if (e instanceof MarketError) throw e;
    throw new MarketError("POE Ninja 更新失敗");
  }
}
