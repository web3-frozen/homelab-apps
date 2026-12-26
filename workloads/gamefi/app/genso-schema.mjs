// The disk cache doubles as the incremental cursor. Never return it verbatim.
export const windowMs = 72 * 3600000;
export const maxTrades = 10000;
const fields = (x, keys) =>
  x !== null && typeof x === "object" && !Array.isArray(x) &&
  Object.keys(x).length === keys.length && keys.every((k) =>
    Object.hasOwn(x, k)
  );
const integer = (n, min, max) =>
  Number.isSafeInteger(n) && n >= min && n <= max;
export const hash = (x) => typeof x === "string" && /^0x[0-9a-f]{64}$/.test(x);
export function validFx(rate, at) {
  return fields(rate, ["at", "hkd"]) &&
    integer(rate.at, at - 86400000, at + 60000) &&
    Number.isFinite(rate.hkd) && rate.hkd > 0 && rate.hkd < 100;
}

export function validGenso(s, now) {
  if (
    !fields(s, ["through", "hash", "at", "collectedAt", "rate", "rows"]) ||
    !integer(s.through, 1, 1e12) || !hash(s.hash) ||
    !integer(s.at, 1704067200000, now + 60000) ||
    !integer(s.collectedAt, s.at - 60000, now + 60000) ||
    !(s.rate === null || validFx(s.rate, s.collectedAt)) ||
    !Array.isArray(s.rows) || s.rows.length > maxTrades
  ) return false;
  const ids = new Set();
  let volume = 0;
  for (const r of s.rows) {
    if (
      !fields(r, [
        "item",
        "side",
        "qty",
        "micro",
        "at",
        "tx",
        "log",
        "recipient",
      ]) ||
      !integer(r.item, 1, 999999) || !["sale", "bid"].includes(r.side) ||
      !integer(r.qty, 1, 1e8) || !integer(r.micro, 1, 1e14) ||
      !integer(r.at, s.at - windowMs + 1, s.at) ||
      !hash(r.tx) || !integer(r.log, 0, 1e7) ||
      typeof r.recipient !== "string" || !/^[0-9a-f]{64}$/.test(r.recipient)
    ) return false;
    const id = r.tx + ":" + r.log;
    if (ids.has(id)) return false;
    ids.add(id);
    volume += r.micro;
  }
  return Number.isSafeInteger(volume);
}
