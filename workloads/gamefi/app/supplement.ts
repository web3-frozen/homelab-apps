import { type Listing, unitPriceSuffix } from "./collect8591.ts";
import { MarketError } from "./data.ts";

export type HKLot = { price: number; qty: number; tw: boolean };
export type HKRow = {
  proof?: HKLot;
  id: string;
  tags: string[];
  title: string;
  price: string;
  age: string;
  origin?: "hk" | "tw" | "unknown";
};
export type CashListing = {
  id: string;
  qty: number;
  price: number;
  bucket: string;
  age: string;
  sold?: number;
  origin?: "hk" | "tw" | "unknown";
};
export type Extra = {
  at?: number;
  seen: number;
  service: number;
  rows: CashListing[];
};
const invalid = () => new MarketError("未能核實公開列表");
const compact = (s: string) => s.normalize("NFKC").replace(/\s+/gu, "");
function amount(value: string) {
  if (
    !/^(?:[1-9]\d{0,7}|[1-9]\d{0,2}(?:,\d{3}){1,2})(?:\.\d{1,2})?$/.test(value)
  ) return null;
  const n = Number(value.replaceAll(",", ""));
  return n > 0 && n <= 1e7 ? n : null;
}
// Reject a second unit or price unless the lot and cross-listed currency
// are both confirmed by the structured fields on the product page.
function unambiguous(
  title: string,
  matched: string,
  qty: number,
  price: number,
  proof?: HKLot,
) {
  if (proof && (proof.qty !== qty || proof.price !== price)) return false;
  const tail = compact(title.slice(matched.length)).replace(
    /[\p{Cf}\p{M}]/gu,
    "",
  );
  if (
    unitPriceSuffix(tail) ||
    /^(?:起|以上|到|至|或|上下|[-~–—∼〜～])|每(?:一|[0-9])|單價|另計|起價|起標/
      .test(tail)
  ) return false;
  if (
    /(?:元|圓|HKD?|\d)(?:[/／⁄∕]|每)(?:[一1]?)?(?:億|萬|E)|每億|每萬/iu.test(
      tail,
    )
  ) return false;
  const lots = [...tail.matchAll(/([0-9,.]+)(億|萬|[Ee])(?:金)?/g)];
  if (lots.some((m) => m[2] === "萬" || amount(m[1]) !== qty)) return false;
  if (
    /(?:HKD?|NT|TWD|\$)\$?[0-9]|[0-9](?:HKD?|[Hh]|圓|台幣|台币)/i.test(tail)
  ) return false;
  const prices = [...tail.matchAll(/([0-9,.]+)元/g)];
  if (prices.length > 1) return false;
  if (
    prices.length === 1 && amount(prices[0][1]) !== price &&
    !(proof?.tw && lots.length === 1)
  ) return false;
  return true;
}
export function kirinProof(
  ask: string,
  units: string,
  tw: boolean,
): HKLot | null {
  const price = compact(ask).match(/^HK\$([\d.,]+)$/i);
  const lot = compact(units).match(/^([\d,.]+)億金$/);
  const p = price && amount(price[1]), q = lot && amount(lot[1]);
  return p && q ? { price: p, qty: q, tw } : null;
}
export function parseHK(
  game: "tgm" | "poe" | "kirinHK",
  items: HKRow[],
): Extra {
  if (!items.length || items.length > 60) throw invalid();
  const result: Extra = { seen: 0, service: 0, rows: [] },
    ids = new Set<string>();
  for (const item of items) {
    const { id } = item;
    const [name, server, category] = item.tags.map(compact);
    if (
      !/^[1-9]\d{6,11}$/.test(id) || !server || !category ||
      item.tags.length !== 3 ||
      (game !== "poe"
        ? name !== "巨商"
        : !/^流亡黯道2(?:PoE2)?(?:\(EA\))?$/i.test(name))
    ) continue;
    if (ids.has(id)) throw invalid();
    ids.add(id);
    result.seen++;
    if (/帳號|代練|代儲|代刷|租借/.test(category)) {
      result.service++;
      continue;
    }
    const raw = compact(item.price).match(/^HK\$([\d.,]+)$/i);
    const price = raw && amount(raw[1]);
    const title = item.title.normalize("NFKC").trim();
    if (
      !price || /收購|求購|代練|代刷|帳號|買入|起售|租借|收幣|代儲/.test(title)
    ) continue;
    const age =
      /^\d{1,3}(?:秒|分鐘|小時|天|日|週|個月|月|年)前$/.test(compact(item.age))
        ? compact(item.age)
        : "";
    if (game === "kirinHK") {
      // Only month/year-old rows can be retained as archive references
      // without independent proof. They never qualify for the four-week median.
      if (!item.proof && !/^[1-9]\d{0,2}(?:個月|月|年)前$/.test(age)) continue;
      if (
        server !== "麒麟" || category !== "遊戲幣" ||
        /魚蛋|國巨|國際服|港服|韓服|青龍|白虎|朱雀|玄武/.test(title)
      ) continue;
      const main = title.match(/^[【〖]([\d,.]+)億金[】〗]/);
      // A ratio listing must end at the complete total. Do not treat
      // "10元/億" as a total by stripping its per-unit suffix.
      const local = title.match(
        /^[【〖]1元=[\d.]+億金[】〗]\s*([\d,.]+)億金=([\d,]+)元$/u,
      );
      const qty = main
        ? amount(main[1])
        : local && amount(local[2]) === price
        ? amount(local[1])
        : null;
      const matched = main?.[0] ?? local?.[0];
      if (
        qty && matched && unambiguous(title, matched, qty, price, item.proof)
      ) {
        result.rows.push({
          id,
          price,
          qty,
          bucket: "kirinHK",
          age,
          origin: item.proof?.tw ? "tw" : item.origin ?? "unknown",
        });
      }
    } else if (game === "tgm") {
      if (!/^(?:遊戲幣|巨幣|道具|巨錢)$/.test(category)) continue;
      const titleClean = compact(title);
      if (
        !/巨錢|巨幣|遊戲幣/.test(titleClean) ||
        /台服|韓服|日服|陸服|港服|台巨|韓巨/.test(titleClean)
      ) continue;
      const verified = /^(國際服|國巨|美服)$/.test(server);
      if (
        !verified && !(server === "其他" && /國服|國際服|國巨/.test(titleClean))
      ) continue;
      const lot = titleClean.match(
        /^(?:國服|國際服|國巨|美服)?(?:巨錢|巨幣|遊戲幣)(?:(\d+(?:\.\d{1,2})?)(?:HKD|HK\$|H))?(\d+(?:\.\d{1,2})?)億(?:轉數快易|轉數快|面交|現貨)?$/i,
      );
      if (!lot || (lot[1] && Number(lot[1]) !== price)) continue;
      const qty = amount(lot[2]);
      if (qty) {
        result.rows.push({
          id,
          price,
          qty,
          bucket: verified && category !== "道具" && !/^國服/.test(titleClean)
            ? "intl"
            : "unknown",
          age,
          origin: item.origin ?? "unknown",
        });
      }
    } else {
      const league = item.tags[1].normalize("NFKC").trim().replace(/\s+/g, " ")
        .match(/^國際服\s*([A-Za-z0-9 '’-]{0,62})$/u);
      const n = title.match(/^[【〖]([\d,]+)顆神聖石\(D\)[】〗]/i);
      if (category !== "遊戲幣" || !league || !n) continue;
      const tail = title.slice(n[0].length);
      if (
        unitPriceSuffix(tail) ||
        /(?:HKD?|NTD?|TWD|[$元圓])\s*\d|\d[\d.,]*\s*(?:元|圓|HKD?|顆|粒)/iu
          .test(tail)
      ) continue;
      const qty = amount(n[1]);
      if (qty) {
        result.rows.push({
          id,
          price,
          qty,
          bucket: league[1].toUpperCase().trim() || "UNSPECIFIED",
          age,
          origin: item.origin ?? "unknown",
        });
      }
    }
  }
  if (!result.seen) throw invalid();
  return result;
}
export function parseTW(
  game: "msu" | "yanyun",
  items: Listing[],
  empty = false,
): Extra {
  const result: Extra = { seen: 0, service: 0, rows: [] };
  if (items.length > 60) throw invalid();
  const ids = new Set<string>();
  for (const row of items) {
    const section = compact(row.section);
    if (
      !(game === "msu" ? /^楓之谷N(?:\/|$)/i : /^燕雲十六聲(?:\/|$)/).test(
        section,
      ) || !/^[1-9]\d{8,11}$/.test(row.id)
    ) continue;
    if (ids.has(row.id)) throw invalid();
    ids.add(row.id);
    result.seen++;
    if (/代儲|代練|帳號|代刷|租借/.test(row.category)) {
      result.service++;
      continue;
    }
    // No reliable exchange unit for Where Winds Meet yet. Count the list only.
    if (
      game !== "msu" || !/^(遊戲幣|楓幣|NESO)$/i.test(compact(row.category))
    ) continue;
    const lot = compact(row.title).match(
      /^(?:【[^】]{1,48}】)?([\d,]+)(萬?)NESO=([\d,]+)元$/i,
    );
    const raw = compact(row.price).match(/^([\d,]+)元$/);
    const price = raw && amount(raw[1]);
    if (!price || !lot || amount(lot[3]) !== price) continue;
    const n = amount(lot[1]);
    if (n) {
      result.rows.push({
        id: row.id,
        price,
        qty: n * (lot[2] ? 1e4 : 1) / 1e5,
        bucket: "neso",
        age: "",
      });
    }
  }
  if (!result.seen && !(items.length === 0 && empty)) throw invalid();
  return result;
}

// Only use a server-confirmed lot. Counters require an exact labelled number.
export function kirinQuote(item: Listing, detail: boolean): CashListing | null {
  if (
    !/^[1-9]\d{8,11}$/.test(item.id) || compact(item.section) !== "巨商/麒麟" ||
    compact(item.category) !== "遊戲幣"
  ) return null;
  const title = compact(item.title);
  if (
    /求購|收購|代練|代儲|代刷|租借|收幣|台服以外|國巨|國際服|港服|韓服|青龍|白虎|朱雀|玄武|帳號|起售|買入|魚蛋/
      .test(title)
  ) return null;
  const lot = title.match(
    /^(?:[【〖][^】〗]{1,48}[】〗])?([\d,.]+)億金=([\d,]+)元/u,
  );
  const label = compact(item.price).match(
    detail ? /^\$([\d,]+)$/ : /^([\d,]+)元$/,
  );
  if (
    !label || !lot || unitPriceSuffix(title.slice(lot[0].length)) ||
    /^(?:起|以上|到|至|或|上下|[-~–—∼〜～])|[0-9][0-9,.]*元/.test(
      title.slice(lot[0].length),
    )
  ) return null;
  const qty = amount(lot[1]), price = amount(label[1]);
  if (!qty || !price || amount(lot[2]) !== price) return null;
  const row: CashListing = {
    id: item.id,
    price,
    qty,
    bucket: "kirin",
    age: "",
    origin: "tw",
  };
  if (detail) {
    if (
      !item.sold ||
      !/^(?:0|[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2})$/.test(item.sold)
    ) return null;
    row.sold = Number(item.sold.replaceAll(",", ""));
  }
  return row;
}
