import { type Entry, hour, MarketError, type Rate } from "./data.ts";
import { checkedPage } from "./checked.ts";
import { type PoeSnapshot } from "./poe.ts";
import type { Extra } from "./supplement.ts";
import { validBoard } from "./schema.mjs";

const gameKeys = [
  "kirin",
  "kirinHK",
  "tgm",
  "poe",
  "ro",
  "artale",
  "msu",
  "yanyun",
] as const;
type Key = typeof gameKeys[number];
type Status = "ok" | "partial" | "failed" | "blocked";
export type Batch = {
  pages: { args: string[]; seen: number; entries: unknown }[];
  status: Record<Key, Status>;
  extra: Partial<Record<Key, Extra>>;
};
type Quote = {
  origin: "tw" | "hk" | "unknown";
  id: string;
  bucket: string;
  price: number | null;
  qty: number;
  at: number;
  age: string;
  sold: number | null;
  soldAt: number | null;
  delta: number | null;
  from: number | null;
};
type Series = {
  at: number | null;
  status: Status;
  seen: number | null;
  service: number;
  rows: Quote[];
};
type Pricing = { at: number; hkd: number; ok: boolean } | null;
export type Board = {
  at: number;
  start: number;
  markets: Record<Key, Series>;
  rates: { twd: Pricing; nxpc: Pricing };
  poe: (PoeSnapshot & { ok: boolean }) | null;
};
function invalid() {
  return new MarketError("公開報價未通過欄位檢查");
}
export function fromBrowser(b: Batch, now: number, start: number) {
  if (!Array.isArray(b.pages) || b.pages.length > 8) throw invalid();
  const used = new Set<string>();
  const entries: Entry[] = [];
  for (const p of b.pages) {
    const key = p.args.join("/");
    if (used.has(key)) throw invalid();
    used.add(key);
    const rows = checkedPage(p.args, p.seen, p.entries, now);
    for (const row of rows) {
      if (row.at < start) {
        throw invalid();
      }
      entries.push(row);
    }
  }
  return entries;
}
const blank = { sold: null, soldAt: null, delta: null, from: null };
function twListings(
  g: "ro" | "artale",
  history: Entry[],
  rate: Pricing,
  now: number,
) {
  const map = new Map<string, Quote>();
  for (const r of history) {
    if (
      r.game !== g || r.kind !== "ask" || r.currency !== "TWD" ||
      !/^tw8591:[1-9]\d{8,11}$/.test(r.id) ||
      r.at < now - 72 * hour || r.at > now
    ) continue;
    const id = r.id.slice(7), older = map.get(id);
    const qty = r.units / 1e8;
    const q: Quote = {
      id,
      origin: "tw",
      bucket: g,
      qty,
      at: r.at,
      age: "",
      price: rate ? r.total / qty * rate.hkd : null,
      ...blank,
    };
    if (older && older.sold !== null && older.soldAt !== null) {
      if (r.sold === undefined) {
        q.sold = older.sold;
        q.soldAt = older.soldAt;
        q.delta = older.delta;
        q.from = older.from;
      } else if (
        r.sold >= older.sold && older.soldAt < r.at &&
        r.at - older.soldAt <= 24 * hour
      ) {
        q.delta = r.sold - older.sold;
        q.from = older.soldAt;
      }
    }
    if (r.sold !== undefined) {
      q.sold = r.sold;
      q.soldAt = r.at;
    }
    map.set(id, q);
  }
  return [...map.values()].sort((a, b) => b.at - a.at).slice(0, 60);
}
export function assemble(
  b: Batch,
  history: Entry[],
  rates: Rate[],
  updated: Rate[],
  start: number,
  now: number,
  poe: PoeSnapshot | undefined,
  prior: Board | null,
): Board {
  const rate = (symbol: Rate["symbol"]): Pricing => {
    const r = rates.find((x) => x.symbol === symbol);
    if (!r || now - r.at > (symbol === "twd" ? 168 : 24) * hour) return null;
    return {
      hkd: r.hkd,
      at: r.at,
      ok: updated.some((x) => x.symbol === symbol && x.at === r.at),
    };
  };
  const twd = rate("twd"), nxpc = rate("nxpc");
  const markets = {} as Record<Key, Series>;
  for (const g of gameKeys) {
    const status = b.status[g];
    if (g === "ro" || g === "artale") {
      const list = b.pages.find((p) => p.args[0] === g && p.args.length === 1);
      const rows = twListings(g, history, twd, now);
      markets[g] = {
        at: rows[0]?.at ?? null,
        status,
        seen: list?.seen ?? null,
        service: 0,
        rows,
      };
      continue;
    }
    const extra = b.extra[g];
    if (!extra) {
      const old = prior?.markets[g];
      markets[g] = old?.at && now - old.at <= 72 * hour
        ? { ...old, status }
        : { at: null, status, seen: null, service: 0, rows: [] };
      continue;
    }
    const fx = g === "msu" || g === "kirin" ? twd?.hkd : 1;
    const at = extra.at ?? start;
    if (at < start || at > now) throw invalid();
    const rows = extra.rows.map((q): Quote => {
      const result: Quote = {
        id: q.id,
        bucket: q.bucket,
        qty: q.qty,
        price: fx ? q.price / q.qty * fx : null,
        origin: g === "msu" || g === "kirin" ? "tw" : q.origin ?? "unknown",
        age: q.age,
        at,
        ...blank,
      };
      if (g === "kirin") {
        const old = prior?.markets[g].rows.find((r) => r.id === q.id);
        if (q.sold !== undefined) {
          result.sold = q.sold;
          result.soldAt = at;
          if (
            old?.soldAt && old.sold !== null && old.sold <= q.sold &&
            old.soldAt < at && at - old.soldAt <= 24 * hour
          ) {
            result.from = old.soldAt;
            result.delta = q.sold - old.sold;
          }
        } else if (old?.soldAt && at - old.soldAt < 24 * hour) {
          result.sold = old.sold;
          result.soldAt = old.soldAt;
        }
      }
      return result;
    });
    markets[g] = {
      at,
      status,
      seen: extra.seen,
      service: extra.service,
      rows,
    };
  }
  const last = prior?.poe;
  const board: Board = {
    at: now,
    start,
    markets,
    rates: { twd, nxpc },
    poe: poe
      ? { ...poe, ok: true }
      : last && now - last.at <= 24 * hour
      ? { ...last, ok: false }
      : null,
  };
  if (!validBoard(board)) throw invalid();
  return board;
}
