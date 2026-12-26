// Shared by the hourly collector and the read-only dashboard.
const gameKeys = [
  "kirin",
  "kirinHK",
  "tgm",
  "poe",
  "ro",
  "artale",
  "msu",
  "yanyun",
];
const fields = (x, keys) =>
  x !== null && typeof x === "object" && !Array.isArray(x) &&
  Object.keys(x).length === keys.length && keys.every((k) =>
    Object.hasOwn(x, k)
  );
const number = (x) =>
  typeof x === "number" && Number.isFinite(x) && x > 0 && x <= 1e14;
const count = (x) => Number.isSafeInteger(x) && x >= 0 && x <= 1e14;
const stamp = (x) =>
  Number.isSafeInteger(x) && x >= 1704067200000 && x < 4102444800000;
const maybe = (v, fn) => v === null || fn(v);
const agePattern = /^(?:\d{1,3}(?:秒|分鐘|小時|天|日|週|個月|月|年)前)?$/u;
const series = {
  kirin: /^kirin$/,
  kirinHK: /^kirinHK$/,
  tgm: /^(intl|unknown)$/,
  poe: /^[A-Z0-9 '’-]{1,62}$/u,
  ro: /^ro$/,
  artale: /^artale$/,
  msu: /^neso$/,
  yanyun: /^$/,
};
function listing(q, g, t) {
  const counter = g === "kirin" || g === "ro" || g === "artale";
  return fields(q, [
    "id",
    "bucket",
    "origin",
    "qty",
    "price",
    "at",
    "age",
    "sold",
    "soldAt",
    "delta",
    "from",
  ]) &&
    (counter || g === "msu"
      ? q.origin === "tw"
      : ["unknown", "hk", "tw"].includes(q.origin)) &&
    typeof q.id === "string" &&
    (/^(?:kirinHK|tgm|poe)$/.test(g) ? /^[1-9]\d{6,11}$/ : /^[1-9]\d{8,11}$/)
      .test(
        q.id,
      ) &&
    typeof q.bucket === "string" && series[g].test(q.bucket) && number(q.qty) &&
    maybe(q.price, number) &&
    typeof q.age === "string" && agePattern.test(q.age) && t(q.at) &&
    (q.sold === null
      ? q.soldAt === null
      : counter && count(q.sold) && t(q.soldAt) && q.soldAt <= q.at) &&
    (q.delta === null
      ? q.from === null
      : count(q.delta) && q.sold !== null && q.sold >= q.delta && t(q.from) &&
        q.from < q.soldAt);
}
export function validBoard(b) {
  if (
    !fields(b, ["at", "start", "markets", "rates", "poe"]) || !stamp(b.at) ||
    !stamp(b.start) || b.start > b.at ||
    !fields(b.markets, gameKeys) || !fields(b.rates, ["twd", "nxpc"])
  ) return false;
  const t = (x) => stamp(x) && x <= b.at;
  for (const key of ["twd", "nxpc"]) {
    const rate = b.rates[key];
    if (
      rate !== null &&
      (!fields(rate, ["at", "hkd", "ok"]) || !t(rate.at) || !number(rate.hkd) ||
        typeof rate.ok !== "boolean")
    ) return false;
  }
  const p = b.poe;
  if (
    p !== null &&
    (!fields(p, ["at", "league", "exalted", "chaos", "ok"]) || !t(p.at) ||
      typeof p.league !== "string" ||
      !/^[a-zA-Z0-9 '’-]{1,128}$/u.test(p.league) || !number(p.exalted) ||
      !number(p.chaos) || typeof p.ok !== "boolean")
  ) return false;
  return gameKeys.every((g) => {
    const m = b.markets[g];
    return fields(m, ["at", "status", "seen", "service", "rows"]) &&
      ["ok", "partial", "failed", "blocked"].includes(m.status) &&
      maybe(m.at, t) &&
      (m.seen === null ? m.status !== "ok" : count(m.seen) && m.seen <= 60) &&
      count(m.service) && m.service <= (m.seen ?? 0) && Array.isArray(m.rows) &&
      m.rows.length <= 60 &&
      (g !== "yanyun" || !m.rows.length) && (!m.rows.length || m.at !== null) &&
      m.rows.every((q) => listing(q, g, t)) && new Set(m.rows.map((q) =>
          q.id
        )).size === m.rows.length;
  });
}

// Neither a cached row nor a fresh exchange rate proves 8591 was readable.
export function publishable(board) {
  return validBoard(board) &&
    Object.values(board.markets).some((m) =>
      (m.status === "ok" || m.status === "partial") &&
      m.rows.some((row) => row.at >= board.start && row.price !== null)
    );
}
