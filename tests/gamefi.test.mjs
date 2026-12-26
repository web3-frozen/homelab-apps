import { strict as assert } from "node:assert";
import { test } from "node:test";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runOnce } from "../workloads/gamefi/app/run.mjs";
import { handler, snapshot } from "../workloads/gamefi/app/server.mjs";
import { hour } from "../workloads/gamefi/app/data.ts";
import { fromBrowser } from "../workloads/gamefi/app/board.ts";

const t0 = Date.parse("2026-02-01T04:58:00Z");
const quote = (time, sold) => ({
  game: "ro",
  server: "查爾斯",
  kind: "ask",
  item: "R幣",
  id: "tw8591-1234567890",
  currency: "TWD",
  at: new Date(time).toISOString(),
  units: 1e8,
  total: 240,
  sold,
});
const batch = (at, sold = 18) => ({
  pages: [
    { args: ["ro"], seen: 1, entries: [quote(at)] },
    { args: ["ro", "1234567890"], seen: 1, entries: [quote(at, sold)] },
  ],
  status: {
    kirin: "blocked",
    kirinHK: "ok",
    tgm: "failed",
    poe: "failed",
    ro: "ok",
    artale: "failed",
    msu: "failed",
    yanyun: "failed",
  },
  extra: {
    kirinHK: {
      at,
      seen: 1,
      service: 0,
      rows: [{
        id: "12345678",
        origin: "tw",
        bucket: "kirinHK",
        price: 240,
        qty: 80,
        age: "2天前",
      }],
    },
  },
});
const defaults = {
  clock: () => t0,
  scrape: () => batch(t0),
  fx: () => ({ rates: [{ at: t0, symbol: "twd", hkd: 0.25 }] }),
  exchange: () => Promise.resolve(null),
};
async function workspace(t) {
  const dir = await mkdtemp(join(tmpdir(), "gamefi-test-"));
  t.after(() => rm(dir, { recursive: true }));
  return dir;
}

test("a restart and concurrent collectors cannot repeat a request within 60 minutes", async (t) => {
  const dir = await workspace(t);
  let visits = 0;
  const opts = {
    ...defaults,
    scrape() {
      visits++;
      return batch(t0);
    },
  };
  await Promise.all([runOnce(dir, opts), runOnce(dir, opts)]);
  assert.equal(
    await runOnce(dir, { ...opts, clock: () => t0 + hour - 1 }),
    t0 + hour,
  );
  assert.equal(visits, 1);
  const old = JSON.parse(await snapshot(join(dir, "latest.json")));
  assert.equal(old.markets.kirinHK.rows[0].price, 3);
  assert.equal(old.markets.kirinHK.rows[0].origin, "tw");
  assert.equal(old.markets.ro.rows[0].delta, null);
  const later = t0 + hour;
  await runOnce(dir, {
    ...defaults,
    clock: () => later,
    scrape: () => batch(later, 21),
    fx: () => ({ rates: [] }),
  });
  const board = JSON.parse(await snapshot(join(dir, "latest.json")));
  assert.equal(board.markets.ro.rows[0].delta, 3);
  assert.equal(board.markets.ro.rows[0].price, 60);
  assert.equal(board.rates.twd.ok, false);
});

test("reject non-public fields, wrong servers, invented sold counts and mismatched lots", () => {
  for (
    const change of [{ seller: "x" }, { server: "elsewhere" }, {
      id: "tw8591-1234567891",
    }, { sold: -4 }]
  ) {
    const bad = batch(t0);
    Object.assign(bad.pages[1].entries[0], change);
    assert.throws(() => fromBrowser(bad, t0, t0));
  }
  const bad = batch(t0);
  bad.pages[0].entries[0].sold = 42;
  assert.throws(() => fromBrowser(bad, t0, t0));
});

test("invalid observations keep the previous board and exhaust this hour's attempt", async (t) => {
  const dir = await workspace(t);
  await runOnce(dir, defaults);
  const path = join(dir, "latest.json");
  const original = await readFile(path, "utf8");
  const bad = batch(t0 + hour);
  bad.extra.kirinHK.rows[0].id = "invalid";
  const opts = { ...defaults, clock: () => t0 + hour, scrape: () => bad };
  await assert.rejects(runOnce(dir, opts));
  await runOnce(dir, opts);
  assert.equal(await readFile(path, "utf8"), original);
});

test("no asset, snapshot or write endpoint is available without the exact HTTPS host and operator", async (t) => {
  const dir = await workspace(t);
  const path = join(dir, "latest.json");
  const host = "gamefi.example.com", ip = "192.0.2.17";
  const headers = {
    host,
    "cf-connecting-ip": ip,
    "x-forwarded-proto": "https",
  };
  await assert.rejects(handler({ cidr: ip + "/24", hostname: host, path }));
  const serve = await handler({ cidr: ip + "/32", hostname: host, path });
  async function send(url, overrides = {}, method = "GET") {
    const out = {};
    await serve({ url, method, headers: { ...headers, ...overrides } }, {
      writeHead(status, responseHeaders) {
        out.status = status;
        out.headers = responseHeaders;
      },
      end(body) {
        out.body = body;
      },
    });
    return out;
  }
  for (const url of ["/", "/app.js", "/style.css", "/api/market"]) {
    for (
      const override of [
        { host: "example.com" },
        { "cf-connecting-ip": undefined },
        { "cf-connecting-ip": "192.0.2.18", "x-forwarded-for": ip },
        { "cf-connecting-ip": ip + ", 192.0.2.18" },
        { "x-forwarded-proto": "http" },
      ]
    ) {
      const denied = await send(url, override);
      assert.equal(denied.status, 403);
      assert.equal(denied.body, "");
    }
  }
  assert.equal((await send("/api/market")).status, 503);
  await runOnce(dir, defaults);
  for (const u of ["/", "/?view=all", "/app.js", "/style.css", "/api/market"]) {
    const res = await send(u);
    assert.equal(res.status, 200);
    assert.match(res.headers["Cache-Control"], /no-store/);
    assert.equal((await send(u, {}, "HEAD")).body, undefined);
  }
  for (
    const u of [
      "/api/sync",
      "/history.json",
      "/../latest.json",
      "/server.mjs",
      "/attempts",
      "//foo",
    ]
  ) {
    assert.equal((await send(u)).status, 404);
    assert.equal((await send(u, {}, "POST")).status, 405);
  }
  await writeFile(path, '{"extra":true}');
  assert.equal((await send("/api/market")).status, 503);
});

test("an older start resuming across the UTC hour cannot supersede a later claim", async (t) => {
  const dir = await workspace(t);
  const later = t0 + 3 * 60000;
  let visits = 0;
  const once = (at) =>
    runOnce(dir, {
      ...defaults,
      clock: () => at,
      scrape() {
        visits++;
        return batch(at);
      },
    });
  await once(later);
  assert.equal(await once(t0), later + hour);
  assert.equal(visits, 1);
});

test("an outage cannot satisfy first readiness or give a prior board a newer timestamp", async (t) => {
  const dir = await workspace(t);
  const path = join(dir, "latest.json");
  const denied = (at) =>
    runOnce(dir, {
      ...defaults,
      clock: () => at,
      scrape: () => ({
        status: Object.fromEntries(
          Object.keys(batch(at).status).map((k) => [k, "blocked"]),
        ),
        pages: [],
        extra: {},
      }),
    });
  await denied(t0);
  await assert.rejects(snapshot(path), { code: "ENOENT" });
  const at = t0 + hour;
  await runOnce(dir, { ...defaults, clock: () => at, scrape: () => batch(at) });
  const original = await snapshot(path);
  await denied(at + hour);
  assert.equal(await snapshot(path), original);
});

test("unit-price suffixes cannot enter a lot-total median", async () => {
  const { parseHK, kirinQuote } = await import(
    "../workloads/gamefi/app/supplement.ts"
  );
  const { offers, target } = await import(
    "../workloads/gamefi/app/collect8591.ts"
  );
  const stone = (suffix) =>
    parseHK("poe", [{
      id: "12345678",
      tags: ["流亡黯道2 PoE2", "國際服 DEMO LEAGUE", "遊戲幣"],
      title: "【10顆神聖石(D)】" + suffix,
      price: "HK$50",
      age: "1天前",
    }]).rows;
  assert.equal(stone("現貨")[0].qty, 10);
  for (
    const suffix of [
      "每顆HK$50",
      "HK$50/顆",
      "50元／D",
      "單價50",
      "每 1 顆 50",
      "每（顆）50",
      "每【一顆】50",
    ]
  ) {
    assert.equal(stone(suffix).length, 0);
  }
  const tw = (suffix) =>
    kirinQuote({
      id: "1234567890",
      section: "巨商/麒麟",
      category: "遊戲幣",
      title: "10億金=100元" + suffix,
      price: "100元",
    }, false);
  assert.equal(tw("現貨").price, 100);
  for (
    const suffix of [
      "/億",
      "／1億",
      " 每億",
      "⁄億",
      "/\u200b億",
      "∕ E",
      "單價",
      "／（億）",
      "／【一億】",
    ]
  ) {
    assert.equal(tw(suffix), null);
    assert.throws(() =>
      offers(target(["ro"]), [{
        id: "1234567890",
        section: "RO仙境傳說Online/查爾斯",
        category: "遊戲幣",
        title: "10億R幣=100元" + suffix,
        price: "100元",
      }], new Date(t0).toISOString())
    );
  }
});

test("the public connectivity test expires on the same process and after a restart", async (t) => {
  const dir = await workspace(t);
  await runOnce(dir, defaults);
  const host = "gamefi.example.com";
  const until = "2026-12-26T14:00:00.000Z";
  const end = Date.parse(until);
  let now = end - 1;
  const config = {
    cidr: "192.0.2.17/32",
    hostname: host,
    path: join(dir, "latest.json"),
    publicTestUntil: until,
    clock: () => now,
  };
  const serve = await handler(config);
  const headers = {
    host,
    "cf-connecting-ip": "2001:db8::4",
    "x-forwarded-proto": "https",
  };
  async function send(server, url = "/", overrides = {}, method = "GET") {
    const out = {};
    await server({ url, method, headers: { ...headers, ...overrides } }, {
      writeHead(status, responseHeaders) {
        out.status = status;
        out.headers = responseHeaders;
      },
      end(body) {
        out.body = body;
      },
    });
    return out;
  }
  for (const ip of ["192.0.2.18", "2001:db8::4"]) {
    for (
      const url of ["/", "/?view=all", "/app.js", "/style.css", "/api/market"]
    ) {
      const result = await send(serve, url, { "cf-connecting-ip": ip });
      assert.equal(result.status, 200);
      assert.match(result.headers["Cache-Control"], /no-store/);
    }
  }
  assert.equal((await send(serve, "/", {}, "HEAD")).body, undefined);
  for (
    const change of [
      { host: "wrong.example.com" },
      { "x-forwarded-proto": "http" },
      { "cf-connecting-ip": undefined },
      { "cf-connecting-ip": "bad" },
      { "cf-connecting-ip": "192.0.2.1, 192.0.2.2" },
    ]
  ) {
    assert.equal((await send(serve, "/", change)).status, 403);
  }
  assert.equal((await send(serve, "/api/sync", {}, "POST")).status, 405);
  assert.equal((await send(serve, "/history.json")).status, 404);
  for (const setting of [undefined, "", "invalid", "2026-12-26"]) {
    const locked = await handler({ ...config, publicTestUntil: setting });
    assert.equal((await send(locked)).status, 403);
  }
  now = end - hour - 1;
  assert.equal((await send(serve)).status, 403);
  now = end - hour;
  assert.equal((await send(serve)).status, 200);
  now = end;
  for (const instance of [serve, await handler(config)]) {
    for (const url of ["/", "/api/market", "/style.css", "/app.js"]) {
      const denied = await send(instance, url);
      assert.equal(denied.status, 403);
      assert.equal(denied.body, "");
      assert.equal(
        (await send(instance, url, { "cf-connecting-ip": "192.0.2.17" }))
          .status,
        200,
      );
    }
  }
});
