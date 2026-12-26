import { games, MarketError } from "./data.ts";

export type SourceGame = "artale" | "ro";
const sites = {
  artale: { name: "Artale楓之谷懷舊版", category: "楓幣" },
  ro: { name: "RO仙境傳說Online", category: "遊戲幣" },
};
export const productId = /^[1-9]\d{8,11}$/;

export function target(args: string[]) {
  const [game, id] = args;
  if (
    (game !== "artale" && game !== "ro") || args.length > 2 ||
    (id !== undefined && !productId.test(id))
  ) {
    throw new MarketError(
      "遊戲或商品編號無效",
    );
  }
  return {
    game: game as SourceGame,
    id,
    url: id ? "https://m.8591.com.tw/v3/mall/detail/" + id : games[game].market,
  };
}

export type Listing = {
  id: string;
  section: string;
  category: string;
  title: string;
  price: string;
  sold?: string;
};

function whole(text: string) {
  if (!/^(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)$/.test(text)) return null;
  const n = Number(text.replaceAll(",", ""));
  return Number.isSafeInteger(n) && n <= 1e14 ? n : null;
}

// A unit price cannot be divided by the advertised quantity again. Strip
// format marks so full-width slashes and hidden separators cannot disguise it.
export function unitPriceSuffix(text: string) {
  // Treat any per-unit marker or division slash following the lot as
  // ambiguous, regardless of spacing or punctuation around the unit.
  const clean = text.normalize("NFKC");
  if (/[每/⁄∕]/u.test(clean)) return true;
  return /單價|per(?:stone|orb|unit|divine)|each/iu.test(
    clean.replace(/[^\p{L}]/gu, ""),
  );
}

// Count only the lot before the first "=", never a promotional exchange rate.
function lot(title: string, item: string, price: number) {
  const normalized = title.normalize("NFKC").trim();
  const parts = normalized.match(
    /^(?:【[^】]{1,48}】\s*)?([\d,]+)(?:\.(\d{1,8}))?([億萬]?)(楓幣|R幣)\s*=\s*([\d,]+)元/u,
  );
  if (!parts || parts[4] !== item || whole(parts[5]) !== price) return null;
  // Only accept one explicit monetary amount after any site ratio badge.
  // Collapse separators so variant typography cannot hide a range.
  const tail = normalized.slice(parts[0].length).replace(
    /[\s\p{Cf}\p{M}]/gu,
    "",
  );
  if (
    unitPriceSuffix(tail) ||
    /\d[\d,.]*(?:元|圓|台幣|台币|NTD?|TWD)|(?:NT\$|\$)\d/i.test(tail) ||
    /^[\p{P}\p{S}]*(?:起|以上|以下|上下|左右|至|到|或|浮動|另計|不等|最低|未稅|每件起|from|andup|to\d)/iu
      .test(tail) ||
    /^[\p{P}\p{S}]*[-~–—∼〜～][\p{P}\p{S}]*\d/u.test(tail)
  ) return null;
  const major = whole(parts[1]);
  const places = parts[3] === "億" ? 8 : parts[3] === "萬" ? 4 : 0;
  const minor = (parts[2] ?? "").replace(/0+$/, "");
  if (major === null || minor.length > places) return null;
  const units = major * 10 ** places + Number(minor.padEnd(places, "0"));
  return Number.isSafeInteger(units) && units > 0 && units <= 1e14
    ? units
    : null;
}

export function offers(
  source: ReturnType<typeof target>,
  rows: Listing[],
  at: string,
) {
  const { game, id } = source;
  const { item, server } = games[game];
  const { name, category } = sites[game];
  const entries = [];
  const seen = new Set<string>();
  if (rows.length > 60 || (id && rows.length !== 1)) {
    throw new MarketError("8591 商品欄數異常，已停止");
  }
  for (const row of rows) {
    if (
      !productId.test(row.id) || (id && row.id !== id) ||
      row.section.replace(/\s/g, "") !== name + "/" + server ||
      row.category.trim() !== category
    ) continue;
    const label = row.price.trim().match(
      id ? /^\$\s*([\d,]+)$/ : /^([\d,]+)元$/,
    );
    const total = label && whole(label[1]);
    if (!total) continue;
    const units = lot(row.title, item, total);
    if (!units) continue;
    if (seen.has(row.id)) throw new MarketError("8591 同頁商品編號重複");
    seen.add(row.id);
    // A counter is accepted only from the detail page's labelled field.
    const sold = id && row.sold !== undefined ? whole(row.sold) : undefined;
    if (id && sold == null) throw new MarketError("8591 未提供精確已售數字");
    entries.push({
      game,
      server,
      kind: "ask" as const,
      item,
      currency: "TWD" as const,
      id: "tw8591-" + row.id,
      at,
      units,
      total,
      sold,
    });
  }
  if (!entries.length) {
    throw new MarketError("沒有符合區服和幣值的放盤，未匯入任何資料");
  }
  return entries;
}
