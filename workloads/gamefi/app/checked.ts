import { target } from "./collect8591.ts";
import { type Entry, games, MarketError, positive } from "./data.ts";

const columns = new Set([
  "game",
  "server",
  "kind",
  "item",
  "currency",
  "id",
  "at",
  "units",
  "total",
  "sold",
]);
const invalid = () => new MarketError("採集結果與指定的 8591 頁面不符");

export function checkedPage(
  args: string[],
  seen: number,
  entries: unknown,
  now: number,
): Entry[] {
  const { game, id } = target(args);
  if (
    !Array.isArray(entries) || !entries.length || !Number.isInteger(seen) ||
    seen < entries.length || seen > 60 || (id && seen !== 1)
  ) throw invalid();
  const ids = new Set<string>();
  return entries.map((r): Entry => {
    if (
      !r || typeof r !== "object" || Object.keys(r).some((k) =>
        !columns.has(k)
      ) ||
      r.kind !== "ask" || r.game !== game || r.item !== games[game].item ||
      r.server !== games[game].server || r.currency !== "TWD" ||
      typeof r.id !== "string" || !/^tw8591-[1-9]\d{8,11}$/.test(r.id) ||
      ids.has(r.id) || !positive(r.units) || !Number.isSafeInteger(r.units) ||
      !positive(r.total) || !Number.isSafeInteger(r.total) ||
      (id
        ? r.id !== "tw8591-" + id || !Number.isSafeInteger(r.sold) ||
          r.sold < 0 || r.sold > 1e14
        : r.sold !== undefined) ||
      typeof r.at !== "string"
    ) throw invalid();
    const at = Date.parse(r.at);
    if (
      !Number.isFinite(at) || at > now || new Date(at).toISOString() !== r.at
    ) {
      throw invalid();
    }
    ids.add(r.id);
    return {
      game,
      at,
      id: r.id.replace(/^tw8591-/, "tw8591:"),
      kind: "ask",
      units: r.units,
      total: r.total,
      currency: "TWD",
      sold: r.sold,
    };
  });
}
