// Public Polygon logs only. No account, marketplace session, signer or RPC proxy.
import { createHash } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import {
  hash,
  maxTrades,
  validFx,
  validGenso,
  windowMs,
} from "./genso-schema.mjs";

const rpcUrl = "https://polygon-bor-rpc.publicnode.com";
const fxUrl =
  "https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=hkd&include_last_updated_at=true";
const sales = "0x863ccdf02b71b9e79374925465f21304fd8b0299";
const bids = "0xf4ef370885873be6f081fa0d0921dbe12778f126";
const sold =
  "0xf64794059de89314ca2ceed4975b06846c466f7f363efeb5559bc29807ad9515";
const filled =
  "0x998b997948f4e52c65d38c04e811ec24af58a769594d592bba1e0bb726646304";
const hex = (n) => "0x" + n.toString(16);
function quantity(x) {
  if (typeof x !== "string" || !/^0x(?:0|[1-9a-f][0-9a-f]{0,12})$/.test(x)) {
    throw new Error("Malformed Polygon quantity");
  }
  return Number(x);
}

async function json(send, url, options, signal, max) {
  const res = await send(url, {
    ...options,
    redirect: "error",
    credentials: "omit",
    signal: AbortSignal.any([signal, AbortSignal.timeout(12000)]),
  });
  if (!res.ok || !res.body) {
    await res.body?.cancel();
    throw new Error("Unavailable public feed");
  }
  let body = "", size = 0;
  const decoder = new TextDecoder("utf-8", { fatal: true });
  for await (const part of res.body) {
    size += part.length;
    if (size > max) throw new Error("Feed exceeds size limit");
    body += decoder.decode(part, { stream: true });
  }
  return JSON.parse(body + decoder.decode());
}

function polygon(send, signal) {
  return async (method, params) => {
    const data = await json(
      send,
      rpcUrl,
      {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
      },
      signal,
      1048576,
    );
    if (
      data?.jsonrpc !== "2.0" || data.id !== 1 || data.error ||
      data.result == null
    ) {
      throw new Error("Invalid Polygon response");
    }
    return data.result;
  };
}

async function block(rpc, n, observed) {
  const b = await rpc("eth_getBlockByNumber", [
    n === "finalized" ? n : hex(n),
    false,
  ]);
  const through = quantity(b.number), at = quantity(b.timestamp) * 1000;
  if (
    !hash(b.hash) || (n !== "finalized" && through !== n) ||
    !Number.isSafeInteger(at)
  ) {
    throw new Error("Invalid Polygon block");
  }
  observeBlock(observed, through, b.hash, at);
  return { through, at, hash: b.hash };
}

function observeBlock({ hashes, blocks }, height, hash, at) {
  const known = blocks.get(hash);
  if (
    (hashes.has(height) && hashes.get(height) !== hash) ||
    (known && (known.height !== height || known.at !== at))
  ) throw new Error("Conflicting Polygon block");
  hashes.set(height, hash);
  blocks.set(hash, { height, at });
}

// Offsets differ for a filled listing and a filled buy order. The amount is
// the whole lot in micro-USDT. Keep the 19-digit ERC-1155 token ID as BigInt.
export function decodeTrade(l, from, to, endTime, observed) {
  const side = l.address === sales ? "sale" : "bid";
  const listing = side === "sale";
  const height = quantity(l.blockNumber);
  if (
    height < from || height > to || l.removed !== false ||
    !hash(l.blockHash) || !hash(l.transactionHash) ||
    !Array.isArray(l.topics) || l.topics.length !== 1 ||
    l.address !== (listing ? sales : bids) ||
    l.topics[0] !== (listing ? sold : filled) ||
    typeof l.data !== "string" ||
    l.data.length !== 2 + 64 * (listing ? 10 : 9) ||
    !/^0x[0-9a-f]+$/.test(l.data)
  ) throw new Error("Unexpected marketplace event");
  const w = l.data.slice(2).match(/.{64}/g).map((v) => BigInt("0x" + v));
  const at = Number(w.at(-1)) * 1000;
  if (
    !Number.isSafeInteger(at) || at > endTime || at < 1704067200000 ||
    (l.blockTimestamp !== undefined && quantity(l.blockTimestamp) * 1000 !== at)
  ) throw new Error("Invalid event time");
  if (observed) observeBlock(observed, height, l.blockHash, at);
  if (w[5] !== 1n) return null; // No non-USDT amounts enter this feed.
  const token = w[listing ? 1 : 2] - 1200000000000000000n;
  const item = Number(token / 10000000n);
  const buyer = w[listing ? 6 : 7];
  if (
    item < 1 || item > 999999 || token % 10000000n !== 0n ||
    buyer <= 0n || buyer >= (1n << 160n)
  ) throw new Error("Invalid item or recipient");
  const qty = Number(w[listing ? 4 : 3]), micro = Number(w[listing ? 2 : 4]);
  if (
    !Number.isSafeInteger(qty) || qty < 1 || !Number.isSafeInteger(micro) ||
    micro < 1
  ) {
    throw new Error("Invalid transaction amount");
  }
  // Equality is useful within an item only. Do not retain wallet addresses.
  const recipient = createHash("sha256").update(item + "/" + buyer.toString(16))
    .digest("hex");
  return {
    item,
    side,
    qty,
    micro,
    at,
    tx: l.transactionHash,
    log: quantity(l.logIndex),
    recipient,
  };
}

async function price(send, signal, at, cached) {
  try {
    const data = (await json(send, fxUrl, {}, signal, 8192)).tether;
    const rate = { at: data.last_updated_at * 1000, hkd: data.hkd };
    if (!Number.isSafeInteger(data.last_updated_at) || !validFx(rate, at)) {
      throw new Error("Invalid rate");
    }
    return rate;
  } catch {
    console.warn("USDT/HKD unavailable, keeping an unexpired quote if present");
    return validFx(cached, at) ? cached : null;
  }
}

export async function collectGenso(previous, {
  send = fetch,
  clock = Date.now,
  signal = AbortSignal.timeout(330000),
  pace = 200,
} = {}) {
  const rpc = polygon(send, signal);
  if (await rpc("eth_chainId", []) !== "0x89") throw new Error("Wrong network");
  // All headers and logs in this scan must agree on height, hash and time.
  const observed = { hashes: new Map(), blocks: new Map() };
  const header = (n) => block(rpc, n, observed);
  const head = await header("finalized");
  const now = clock();
  if (Math.abs(now - head.at) > 10 * 60000 || head.at > now + 60000) {
    throw new Error("Stale or future Polygon head");
  }
  const cutoff = head.at - windowMs;
  let rows = [], start;
  if (previous != null && !validGenso(previous, now)) {
    throw new Error("Bad prior trades");
  }
  if (previous && previous.at > cutoff) {
    if (previous.at >= head.at || previous.through >= head.through) {
      throw new Error("Non-advancing Polygon head");
    }
    const anchor = await header(previous.through);
    if (anchor.hash === previous.hash && anchor.at === previous.at) {
      rows = previous.rows.filter((r) => r.at > cutoff);
      start = previous.through + 1;
    }
  }
  if (start === undefined) {
    // Bootstrap or reorg. Verify the left edge instead of assuming a block time.
    start = head.through - 180000;
    if ((await header(start)).at > cutoff) {
      start = head.through - 270000;
      if ((await header(start)).at > cutoff) {
        throw new Error("Window incomplete");
      }
    }
  }
  if (start < 1 || head.through - start > 270000) {
    throw new Error("Too many blocks");
  }
  const seen = new Map();
  for (let from = start; from <= head.through; from += 1000) {
    if (from !== start) await sleep(pace, undefined, { signal });
    const to = Math.min(from + 999, head.through);
    const logs = await rpc("eth_getLogs", [{
      fromBlock: hex(from),
      toBlock: hex(to),
      address: [sales, bids],
      topics: [[sold, filled]],
    }]);
    if (!Array.isArray(logs) || logs.length >= 1000) {
      throw new Error("Invalid log batch");
    }
    for (const log of logs) {
      const row = decodeTrade(log, from, to, head.at, observed);
      // Only exact repeats of the same event are harmless. Include payment
      // currency and all raw ABI words, even for excluded settlement types.
      const key = log.transactionHash + ":" + quantity(log.logIndex);
      const event = createHash("sha256").update(JSON.stringify([
        log.blockNumber,
        log.blockHash,
        log.address,
        log.topics[0],
        log.data,
      ])).digest("hex");
      if (seen.has(key)) {
        if (seen.get(key) !== event) {
          throw new Error("Conflicting Polygon event");
        }
        continue;
      }
      seen.set(key, event);
      if (seen.size > 3 * maxTrades) throw new Error("Too many raw events");
      if (row && row.at > cutoff) rows.push(row);
      if (rows.length > maxTrades) throw new Error("Too many trades");
    }
  }
  await header(head.through);
  const ordered = [...observed.blocks.values()].sort((a, b) =>
    a.height - b.height
  );
  for (let i = 1; i < ordered.length; i++) {
    if (ordered[i].at < ordered[i - 1].at) {
      throw new Error("Non-monotonic Polygon timestamps");
    }
  }
  // The finalized block lags wall time, especially during a cold scan.
  const collectedAt = clock();
  const rate = await price(send, signal, collectedAt, previous?.rate);
  rows.sort((a, b) => b.at - a.at || b.log - a.log);
  const snapshot = { ...head, collectedAt, rate, rows };
  if (!validGenso(snapshot, clock())) {
    throw new Error("Incomplete or duplicate trades");
  }
  return snapshot;
}
