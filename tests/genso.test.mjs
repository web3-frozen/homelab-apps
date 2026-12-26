import { strict as assert } from "node:assert";
import { test } from "node:test";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { collectGenso, decodeTrade } from "../workloads/gamefi/app/genso.mjs";
import { validGenso, windowMs } from "../workloads/gamefi/app/genso-schema.mjs";
import { runGenso } from "../workloads/gamefi/app/run.mjs";
import { gensoSnapshot, handler } from "../workloads/gamefi/app/server.mjs";
import {
  estimate,
  summarize,
  tradesCsv,
  usableHkd,
} from "../workloads/gamefi/app/genso.js";

const at = Date.parse("2026-03-01T04:00:00Z");
const hex = (n) => "0x" + n.toString(16);
const hash = (n) => "0x" + n.toString(16).padStart(64, "0");
const sale = "0x863ccdf02b71b9e79374925465f21304fd8b0299";
const bid = "0xf4ef370885873be6f081fa0d0921dbe12778f126";
const sold =
  "0xf64794059de89314ca2ceed4975b06846c466f7f363efeb5559bc29807ad9515";
const filled =
  "0x998b997948f4e52c65d38c04e811ec24af58a769594d592bba1e0bb726646304";

function log(n, {
  timestamp = at,
  item = 125,
  isBid = false,
  token = 1200000000000000000n + BigInt(item) * 10000000n,
  qty = 2,
  micro = 22000,
  buyer = 88,
  currency = 1,
  block = 800000,
  index = 2,
} = {}) {
  const values = isBid
    ? [21, 100, token, qty, micro, currency, 76, buyer, timestamp / 1000]
    : [87, token, micro, 76, qty, currency, buyer, 1, 80, timestamp / 1000];
  return {
    removed: false,
    blockHash: hash(block),
    blockNumber: hex(block),
    blockTimestamp: hex(timestamp / 1000),
    address: isBid ? bid : sale,
    topics: [isBid ? filled : sold],
    transactionHash: hash(n),
    logIndex: hex(index),
    data: "0x" + values.map((v) => v.toString(16).padStart(64, "0")).join(""),
  };
}
const trade = (n, opts) => decodeTrade(log(n, opts), 799000, 800000, at);
const snap = () => ({
  at,
  collectedAt: at,
  through: 800000,
  hash: hash(800000),
  rate: { at, hkd: 7.84 },
  rows: [
    trade(1),
    trade(2, { isBid: true }),
    trade(3, { buyer: 99 }),
    trade(4, { item: 57 }),
  ],
});
async function folder(t) {
  const dir = await mkdtemp(join(tmpdir(), "genso-test-"));
  t.after(() => rm(dir, { recursive: true }));
  return dir;
}

test("both exchange events use the lot total, exact token ID and item-scoped recipients", () => {
  const list = trade(1, { qty: 3, micro: 6600000, item: 57 });
  const buy = trade(2, { isBid: true, qty: 31, micro: 248000 });
  assert.equal(list.micro / list.qty, 2200000);
  assert.equal(buy.micro / buy.qty, 8000);
  assert.equal(buy.item, 125);
  assert.equal(list.item, 57);
  assert.equal(list.side, "sale");
  assert.equal(buy.side, "bid");
  assert.notEqual(list.recipient, buy.recipient);
  assert.equal(buy.recipient, trade(7).recipient);
  assert.equal(trade(1, { currency: 6 }), null);
  for (
    const opts of [{ token: 1200000000570000001n }, { qty: 0 }, { buyer: 0 }, {
      micro: 9007199254740993n,
    }, { timestamp: at + 1000 }]
  ) {
    assert.throws(() => trade(1, opts));
  }
  for (
    const change of [
      { removed: true },
      { address: bid },
      { topics: [filled] },
      { data: "0xb" },
      { blockNumber: "0xc3501" },
      { blockTimestamp: hex(at / 1000 - 1) },
      { transactionHash: "bad" },
    ]
  ) {
    assert.throws(() =>
      decodeTrade({ ...log(1), ...change }, 799000, 800000, at)
    );
  }
});

test("strict cache rejects duplicate events, overflow, unknown fields and expired rows", () => {
  const b = snap();
  assert.ok(validGenso(b, at));
  assert.ok(validGenso({ ...b, rows: [] }, at));
  assert.ok(
    validGenso({ ...b, rows: b.rows.concat(trade(1, { index: 3 })) }, at),
  );
  for (
    const rows of [
      [trade(1), trade(1)],
      [trade(1, { timestamp: at - windowMs })],
      [{ ...trade(2), wallet: "not for publication" }],
      [{ ...trade(3), micro: 2e14 }],
      [{ ...trade(1), recipient: "address" }],
      [{ ...trade(1), side: "ask" }],
    ]
  ) {
    assert.equal(validGenso({ ...b, rows }, at), false);
  }
  for (
    const prop of [
      { at: at + 61000 },
      { extra: 1 },
      { collectedAt: at + 61000 },
      { collectedAt: at - 61000 },
      {
        rate: { at: at - 86400001, hkd: 7.8 },
      },
      { rate: { at, hkd: 0 } },
    ]
  ) {
    assert.equal(validGenso({ ...b, ...prop }, at), false);
  }
});

function feed(
  {
    head = 800000,
    now = at,
    events = [log(9)],
    badNetwork = false,
    breakAt = 0,
    badFx = false,
    reorg = false,
    changed = false,
    time = now,
  } = {},
) {
  const ranges = [];
  function send(url, opts) {
    assert.equal(opts.redirect, "error");
    assert.equal(opts.credentials, "omit");
    assert.ok(opts.signal instanceof AbortSignal);
    if (url.startsWith("https://api.coingecko.com/")) {
      return badFx
        ? new Response("", { status: 429 })
        : Response.json({ tether: { hkd: 7.84, last_updated_at: now / 1000 } });
    }
    assert.equal(url, "https://polygon-bor-rpc.publicnode.com");
    const { method, params } = JSON.parse(opts.body);
    let result;
    if (method === "eth_chainId") result = badNetwork ? "0x1" : "0x89";
    else if (method === "eth_getBlockByNumber") {
      const n = params[0] === "finalized" ? head : Number(params[0]);
      const conflict = (reorg && n === 800000) ||
        (changed && n === head && params[0] !== "finalized");
      result = {
        number: hex(n),
        hash: hash(n + Number(conflict)),
        timestamp: hex(time / 1000 - (head - n) * 2),
      };
    } else {
      assert.equal(method, "eth_getLogs");
      const [x] = params;
      assert.deepEqual(x.address, [sale, bid]);
      assert.deepEqual(x.topics, [[sold, filled]]);
      const from = Number(x.fromBlock), to = Number(x.toBlock);
      assert.ok(to >= from && to - from < 1000);
      if (ranges.length) assert.equal(ranges.at(-1)[1] + 1, from);
      ranges.push([from, to]);
      if (ranges.length === breakAt) {
        return Response.json({ jsonrpc: "2.0", id: 1, error: { code: -1 } });
      }
      result = events.filter((l) =>
        Number(l.blockNumber) >= from && Number(l.blockNumber) <= to
      );
    }
    return Response.json({ jsonrpc: "2.0", id: 1, result });
  }
  return { ranges, options: { send, clock: () => now, pace: 0 } };
}

test("cold start spans 72 hours and the next pass fetches only the contiguous gap", async () => {
  const f = feed({
    events: [
      log(1),
      log(2, { currency: 6 }),
      log(3, { block: 670400, timestamp: at - windowMs }),
      log(4, { block: 670401, timestamp: at - windowMs + 2000 }),
    ],
  });
  const b = await collectGenso(null, f.options);
  assert.deepEqual(b.rows.map((r) => r.tx), [hash(1), hash(4)]);
  assert.equal(f.ranges.at(-1)[1], 800000);
  assert.ok(f.ranges[0][0] <= 670400);
  const now = at + 3600000, head = 801800;
  const next = feed({
    head,
    now,
    events: [log(10, { block: head, timestamp: now, isBid: true })],
  });
  const updated = await collectGenso(b, next.options);
  assert.deepEqual(next.ranges, [[800001, 801000], [801001, 801800]]);
  assert.deepEqual(updated.rows.map((r) => r.tx), [hash(10), hash(1)]);
  assert.equal(updated.rate.at, now);
});

test("a complete window with no USDT trades publishes zero and can advance", async () => {
  const cold = feed({ events: [log(1, { currency: 6 })] });
  const empty = await collectGenso(null, cold.options);
  assert.deepEqual(empty.rows, []);
  assert.equal(cold.ranges.at(-1)[1], empty.through);
  const head = 801800, now = at + 3600000;
  const next = feed({ head, now, events: [] });
  const updated = await collectGenso(empty, next.options);
  assert.equal(updated.through, head);
  assert.deepEqual(updated.rows, []);
  const recent = feed({
    head,
    now,
    events: [log(2, { block: head, timestamp: now })],
  });
  assert.equal((await collectGenso(empty, recent.options)).rows.length, 1);
});

test("FX uses collection time while the trade window ends at the finalized timestamp", async () => {
  const head = 801800, time = at + 3600000, now = time + 120000;
  const sample = feed({
    head,
    time,
    now,
    events: [log(9, { block: head, timestamp: time })],
  });
  const result = await collectGenso(snap(), sample.options);
  assert.equal(result.at, time);
  assert.equal(result.collectedAt, now);
  assert.deepEqual(result.rate, { at: now, hkd: 7.84 });
  assert.ok(validGenso(result, now));
  const prior = { ...snap(), rate: { at: time - 86400000, hkd: 7.8 } };
  const unavailable = feed({ head, time, now, badFx: true });
  assert.equal((await collectGenso(prior, unavailable.options)).rate, null);
});

test("identical logs collapse, conflicting events and block hashes fail closed", async () => {
  const head = 801800, now = at + 3600000;
  const run = (events) =>
    collectGenso(snap(), feed({ head, now, events }).options);
  const first = log(7, { block: head - 1, timestamp: now - 2000 });
  const last = log(8, { block: head, timestamp: now });
  const ok = await run([first, { ...first }, last, { ...last }]);
  assert.equal(ok.rows.length, snap().rows.length + 2);
  await assert.rejects(
    run([{ ...last, blockHash: hash(999) }]),
    /Conflicting Polygon block/,
  );
  await assert.rejects(
    run([log(9, { block: head, timestamp: now - 1000 })]),
    /Conflicting Polygon block/,
  );
  await assert.rejects(
    run([first, { ...first, transactionHash: hash(10), blockHash: hash(999) }]),
    /Conflicting Polygon block/,
  );
  await assert.rejects(
    run([first, log(10, { block: head - 1, timestamp: now - 3599000 })]),
    /Conflicting Polygon block/,
  );
  await assert.rejects(
    run([first, {
      ...log(10, { block: head - 1500, timestamp: now - 3000000 }),
      blockHash: first.blockHash,
    }]),
    /Conflicting Polygon block/,
  );
  await assert.rejects(
    run([last, log(8, { block: head, timestamp: now, qty: 99 })]),
    /Conflicting Polygon event/,
  );
  await assert.rejects(
    run([last, log(8, { block: head, timestamp: now, currency: 6 })]),
    /Conflicting Polygon event/,
  );
  await assert.rejects(
    run([last, log(8, { block: head - 1200, timestamp: now - 240000 })]),
    /Conflicting Polygon event/,
  );
});

test("bootstrap logs must match the fetched left boundary header", async () => {
  const left = 800000 - 180000;
  for (const blockHash of [hash(1), hash(left)]) {
    const sample = feed({
      events: [{
        ...log(11, { block: left, timestamp: at - 3000 }),
        blockHash,
      }],
    });
    await assert.rejects(
      collectGenso(null, sample.options),
      /Conflicting Polygon block/,
    );
  }
});

test("incremental logs cannot reuse the previous anchor or predate it", async () => {
  const head = 801800, now = at + 3600000;
  const event = log(11, { block: head - 1, timestamp: now - 2000 });
  const bad = feed({
    head,
    now,
    events: [{ ...event, blockHash: snap().hash }],
  });
  await assert.rejects(
    collectGenso(snap(), bad.options),
    /Conflicting Polygon block/,
  );
  const before = feed({
    head,
    now,
    events: [log(12, { block: head - 1, timestamp: at - 1000 })],
  });
  await assert.rejects(
    collectGenso(snap(), before.options),
    /Non-monotonic Polygon timestamps/,
  );
});

test("rebuild after a changed anchor, fail closed for bad network, gaps and changing head", async () => {
  const now = at + 3600000, head = 801800;
  const cold = feed({
    now,
    head,
    reorg: true,
    events: [log(6, { block: head, timestamp: now })],
  });
  const recovered = await collectGenso(snap(), cold.options);
  assert.equal(recovered.rows.length, 1);
  assert.equal(recovered.rows[0].tx, hash(6));
  for (
    const bad of [
      { badNetwork: true },
      { breakAt: 2 },
      { time: now - 660000 },
      { changed: true },
    ]
  ) {
    const sample = feed({ now, head, ...bad });
    await assert.rejects(collectGenso(snap(), sample.options));
  }
  const offline = feed({ now, head, badFx: true });
  assert.deepEqual(
    (await collectGenso(snap(), offline.options)).rate,
    snap().rate,
  );
  const prior = { ...snap(), rate: { at: at - 86400000, hkd: 7.8 } };
  assert.equal(
    (await collectGenso(prior, feed({ now, head, badFx: true }).options)).rate,
    null,
  );
});

test("hourly lease, failed updates and concurrent starts do not overwrite a valid snapshot", async (t) => {
  const dir = await folder(t);
  let calls = 0;
  const opts = {
    clock: () => at,
    load: (prev) => {
      assert.equal(prev, null);
      calls++;
      return snap();
    },
  };
  await Promise.all([runGenso(dir, opts), runGenso(dir, opts)]);
  await runGenso(dir, { ...opts, clock: () => at + 3599999 });
  assert.equal(calls, 1);
  const path = join(dir, "genso.json"), before = await readFile(path, "utf8");
  const bad = {
    clock: () => at + 3600000,
    load: (prev) => {
      calls++;
      assert.deepEqual(prev, snap());
      return {
        ...prev,
        rows: [prev.rows[0], prev.rows[0]],
        at: at + 3600000,
        collectedAt: at + 3600000,
      };
    },
  };
  await assert.rejects(runGenso(dir, bad));
  await runGenso(dir, bad);
  assert.equal(calls, 2);
  assert.equal(await readFile(path, "utf8"), before);
  await assert.rejects(readFile(join(dir, "latest.json")), { code: "ENOENT" });
});

test("the protected endpoint never serves raw cache fields, unrelated paths, or unauthorised conditional requests", async (t) => {
  const dir = await folder(t), path = join(dir, "genso.json");
  const headers = {
    host: "gamefi.example.com",
    "cf-connecting-ip": "192.0.2.1",
    "x-forwarded-proto": "https",
  };
  const serve = await handler({
    cidr: "192.0.2.1/32",
    hostname: headers.host,
    path: join(dir, "latest.json"),
  });
  async function call(url, overrides = {}, method = "GET") {
    const out = {};
    await serve({ url, headers: { ...headers, ...overrides }, method }, {
      writeHead(status, h) {
        out.status = status;
        out.headers = h;
      },
      end(body) {
        out.body = body;
      },
    });
    return out;
  }
  assert.equal((await call("/api/genso")).status, 503);
  await writeFile(path, JSON.stringify(snap()));
  const r = await call("/api/genso");
  assert.equal(r.status, 200);
  assert.match(r.headers["Cache-Control"], /no-store/);
  const p = JSON.parse(r.body);
  assert.equal(p.rate, null);
  assert.equal(p.names[125], "Fire Dragon Callstone Shard");
  assert.deepEqual(p.rows.map((x) => x.buyer), [1, 1, 2, 1]);
  assert.ok(
    !r.body.includes("recipient") && !r.body.includes(trade(1).recipient),
  );
  const tag = { "if-none-match": r.headers.ETag };
  assert.equal((await call("/api/genso", tag)).status, 304);
  const compressed = { "if-none-match": "W/" + r.headers.ETag };
  const unchanged = await call("/api/genso", compressed);
  assert.equal(unchanged.status, 304);
  assert.equal(unchanged.body, "");
  assert.equal(unchanged.headers.ETag, r.headers.ETag);
  assert.match(unchanged.headers["Cache-Control"], /no-store/);
  assert.equal((await call("/api/genso", compressed, "HEAD")).status, 304);
  assert.equal(
    (await call("/api/genso", {
      ...compressed,
      "cf-connecting-ip": "192.0.2.2",
    })).status,
    403,
  );
  const now = Date.now();
  const empty = {
    ...snap(),
    at: now,
    collectedAt: now,
    rate: { at: now, hkd: 7.8 },
    rows: [],
  };
  await writeFile(path, JSON.stringify(empty));
  const fresh = await call("/api/genso", tag);
  assert.equal(fresh.status, 200);
  assert.equal((await call("/api/genso", compressed)).status, 200);
  assert.deepEqual(JSON.parse(fresh.body).rows, []);
  assert.deepEqual(JSON.parse(fresh.body).rate, empty.rate);
  assert.notEqual(fresh.headers.ETag, r.headers.ETag);
  await writeFile(path, JSON.stringify(snap()));
  assert.equal((await call("/api/genso", {}, "POST")).status, 405);
  assert.equal((await call("/api/genso", {}, "HEAD")).body, undefined);
  for (
    const url of [
      "/genso.json",
      "/genso.sqlite",
      "/genso.mjs",
      "/api/genso/other",
    ]
  ) {
    assert.equal((await call(url)).status, 404);
  }
  for (const url of ["/api/genso", "/genso.js", "/?view=genso"]) {
    for (
      const override of [{ host: "untrusted.test" }, {
        "x-forwarded-proto": "http",
      }, { "cf-connecting-ip": "192.0.2.2" }]
    ) {
      const denied = await call(url, { ...tag, ...override });
      assert.equal(denied.status, 403);
      assert.equal(denied.body, "");
    }
  }
  await writeFile(path, JSON.stringify({ ...snap(), privateData: true }));
  await assert.rejects(gensoSnapshot(path));
  assert.equal((await call("/api/genso", tag)).status, 503);
  assert.equal((await call("/api/genso", compressed)).status, 503);
});

test("the browser withholds expired HKD even while the API is unavailable", () => {
  const quote = { at, hkd: 7.84 };
  assert.equal(usableHkd(quote, at + 86400000), 7.84);
  for (
    const q of [null, quote, { at, hkd: -1 }, { at: at + 86600000, hkd: 7.84 }]
  ) {
    const hkd = usableHkd(q, at + 86400001);
    assert.equal(hkd, null);
    const priced = estimate({
      hkd,
      unit: 1,
      fee: 10,
      count: 2,
      perDollar: 10000,
      other: 0,
      minutes: 30,
    });
    assert.equal(priced.net, null);
    assert.equal(priced.hourly, null);
    assert.equal(priced.deposit, 20);
  }
});

test("per-lot medians, CSV, per-item R costs and hourly net include loss and unknown scenarios", () => {
  const rows = [{ ...trade(1), buyer: 1 }, {
    ...trade(2, { qty: 31, micro: 620000 }),
    buyer: 1,
  }, { ...trade(3, { qty: 3, micro: 6000000, isBid: true }), buyer: 2 }];
  const [g] = summarize(rows, (a) => a.reduce((s, x) => s + x, 0) / a.length);
  assert.equal(g.sale.price, 0.0155);
  assert.equal(g.bid.price, 2);
  assert.equal(g.buyers, 2);
  assert.equal(g.qty, 36);
  const csv = tradesCsv(rows, { 125: "Fire Dragon Callstone Shard" });
  assert.ok(csv.includes("2026-03-01 12:00:00") && csv.includes("Fire Dragon"));
  assert.ok(!csv.includes("recipient"));
  const inputs = {
    unit: 0.011,
    hkd: 7.84,
    count: 2,
    fee: 10,
    perDollar: 10000,
    other: 0.15,
    minutes: 30,
  };
  const calc = estimate(inputs);
  assert.equal(calc.deposit, 20);
  assert.ok(Math.abs(calc.limit - 0.069776) < 1e-10);
  assert.ok(Math.abs(calc.net + 0.010448) < 1e-10);
  assert.ok(Math.abs(calc.hourly + 0.020896) < 1e-10);
  for (const key of ["unit", "hkd", "count", "fee", "perDollar", "other"]) {
    assert.equal(estimate({ ...inputs, [key]: null }).net, null);
  }
  assert.equal(estimate({ ...inputs, minutes: null }).hourly, null);
  assert.ok(estimate({ ...inputs, other: 0 }).net > 0);
});
