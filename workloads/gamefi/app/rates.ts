import {
  day,
  hour,
  MarketError,
  positive,
  type Rate,
  sources,
} from "./data.ts";

export function validRate(rate: Rate, now: number) {
  const age = now - rate.at;
  return Number.isFinite(age) && age >= 0 &&
    age <= (rate.symbol === "nxpc" ? 24 * hour : 7 * day) && positive(rate.hkd);
}

export function parseRate(
  symbol: Rate["symbol"],
  body: string,
  now: number,
): Rate {
  const invalid = new MarketError("價格、時間或來源格式異常");
  let rate: Rate;
  if (symbol === "nxpc") {
    let data;
    try {
      data = JSON.parse(body)?.nexpace;
    } catch {
      throw invalid;
    }
    if (
      !data || !positive(data.hkd, 1e6) ||
      !Number.isSafeInteger(data.last_updated_at) ||
      !Number.isFinite(data.hkd_24h_change) || data.hkd_24h_change < -100 ||
      !Number.isFinite(data.hkd_24h_vol) || data.hkd_24h_vol < 0
    ) throw invalid;
    rate = {
      symbol,
      hkd: data.hkd,
      at: data.last_updated_at * 1000,
      volume: data.hkd_24h_vol,
      change: data.hkd_24h_change,
    };
  } else {
    const date = body.match(/\b(20\d\d\/\d\d\/\d\d) (\d\d:\d\d)\b/);
    const lines = body.match(/<tr\b[^>]*>[\s\S]*?<\/tr>/gi)?.filter((x) =>
      x.includes("港幣 (HKD)")
    );
    if (lines?.length !== 1 || !date) throw invalid;
    const bid = Number(
      lines[0].match(/<td data-table="本行即期買入"[^>]*>\s*([\d.]+)\s*<\/td>/)
        ?.[1],
    );
    const ask = Number(
      lines[0].match(/<td data-table="本行即期賣出"[^>]*>\s*([\d.]+)\s*<\/td>/)
        ?.[1],
    );
    if (
      !positive(bid, 20) || bid < 1 || !positive(ask, 20) || ask < bid ||
      ask > 1.1 * bid
    ) throw invalid;
    const stamp = date[1].replaceAll("/", "-") + "T" + date[2];
    const at = Date.parse(stamp + ":00+08:00");
    if (
      !Number.isFinite(at) ||
      new Date(at + 8 * hour).toISOString().slice(0, 16) !== stamp
    ) throw invalid;
    rate = { symbol, hkd: 2 / (bid + ask), at };
  }
  if (!validRate(rate, now)) throw new MarketError("來源時間過舊或在未來");
  return rate;
}

export async function fetchRates(send = fetch, timestamp = Date.now) {
  const rates: Rate[] = [], errors: string[] = [];
  await Promise.all((["nxpc", "twd"] as const).map(async (symbol) => {
    try {
      const response = await send(sources[symbol], {
        redirect: "error",
        signal: AbortSignal.timeout(10000),
        credentials: "omit",
      });
      if (!response.ok || !response.body) {
        await response.body?.cancel();
        throw new MarketError("HTTP " + response.status);
      }
      const text = new TextDecoder("utf-8", { fatal: true });
      let body = "", length = 0;
      for await (const part of response.body) {
        length += part.length;
        if (length > 524288) throw new MarketError("回應過大");
        body += text.decode(part, { stream: true });
      }
      rates.push(parseRate(symbol, body + text.decode(), timestamp()));
    } catch (e) {
      errors.push(
        (symbol === "nxpc" ? "CoinGecko" : "臺灣銀行") + " 更新失敗，" +
          (e instanceof MarketError ? e.message : "連線或編碼異常") +
          "。僅在有效期限內沿用舊值。",
      );
    }
  }));
  return { rates, errors };
}
