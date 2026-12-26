// Keep servers distinct, even where listings share a currency.
export const games = {
  ro: {
    server: "查爾斯",
    item: "R幣",
    market:
      "https://www.8591.com.tw/v3/mall/list/22?action=list&id=22&module=mallList&searchType=0",
  },
  artale: {
    server: "繁中服",
    item: "楓幣",
    market:
      "https://www.8591.com.tw/v3/mall/list/61990?searchServer=64071&searchType=0",
  },
  tgm: { market: "https://www.8591.com.hk/mall/list/12?s=94" },
} as const;
export const sources = {
  twd: "https://rate.bot.com.tw/xrt/all/day?Lang=zh-TW",
  nxpc:
    "https://api.coingecko.com/api/v3/simple/price?ids=nexpace&vs_currencies=hkd&include_24hr_vol=true&include_24hr_change=true&include_last_updated_at=true",
};
export const hour = 3600000;
export const day = hour * 24;
export type Rate = {
  symbol: "nxpc" | "twd";
  at: number;
  hkd: number;
  volume?: number;
  change?: number;
};
export type Entry = {
  game: "ro" | "artale";
  at: number;
  id: string;
  kind: "ask";
  units: number;
  total: number;
  currency: "TWD";
  sold?: number;
};
export class MarketError extends Error {}

export function positive(n: unknown, max = 1e14): n is number {
  return typeof n === "number" && Number.isFinite(n) && n >= 1e-10 && n <= max;
}
