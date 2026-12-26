import { readFile, rename, writeFile } from "node:fs/promises";
import { join } from "node:path";
import process from "node:process";
import { setTimeout as sleep } from "node:timers/promises";
import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { publishable } from "./schema.mjs";
import { assemble, fromBrowser } from "./board.ts";
import { hour } from "./data.ts";
import { fetchPoe } from "./poe.ts";
import { fetchRates, validRate } from "./rates.ts";
import { collectGenso } from "./genso.mjs";
import { validGenso } from "./genso-schema.mjs";

async function read(path, fallback) {
  try {
    return JSON.parse(await readFile(path, "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return fallback;
    throw error;
  }
}

async function publish(path, value) {
  const temp = path + "." + randomUUID();
  await writeFile(temp, JSON.stringify(value), {
    mode: 0o600,
    flag: "wx",
    flush: true,
  });
  await rename(temp, path);
}

async function collect() {
  const { launch } = await import("./8591-browser.mjs");
  const { batch } = await import("./live-browser.mjs");
  const firefox = await launch();
  try {
    return await batch(firefox);
  } finally {
    await firefox.close();
  }
}

// Claim the rolling one-hour window before any outbound request. One durable
// row serializes all starters, including restarts either side of a UTC boundary.
function claim(dir, clock, file = "collector.sqlite") {
  const db = new DatabaseSync(join(dir, file));
  try {
    db.exec("PRAGMA busy_timeout = 5000");
    db.exec("BEGIN IMMEDIATE");
    db.exec(
      "CREATE TABLE IF NOT EXISTS schedule (id INTEGER PRIMARY KEY CHECK(id=1), started INTEGER NOT NULL) STRICT",
    );
    const start = clock();
    if (!Number.isSafeInteger(start) || start < 0) {
      throw new Error("Invalid clock");
    }
    const last = db.prepare("SELECT started FROM schedule WHERE id=1").get();
    const next = last ? last.started + hour : 0;
    if (start >= next) {
      db.prepare("INSERT OR REPLACE INTO schedule (id,started) VALUES (1,?)")
        .run(start);
    }
    db.exec("COMMIT");
    return { start, next };
  } finally {
    // Closing also rolls back any uncommitted transaction after a failure.
    db.close();
  }
}

// Independent slots let an upgrade bootstrap Polygon without repeating any
// browser request, even if the latest 8591 observation is only minutes old.
export async function runGenso(
  dir,
  { clock = Date.now, load = collectGenso } = {},
) {
  const { start, next } = claim(dir, clock, "genso.sqlite");
  if (start < next) return next;
  const path = join(dir, "genso.json");
  const previous = await read(path, null);
  const value = await load(previous, { clock });
  if (
    !validGenso(value, clock()) || value.at < start - 600000 ||
    (previous && value.at <= previous.at)
  ) throw new Error("Unusable Polygon snapshot");
  await publish(path, value);
  console.info("Polygon", value.through, "USDT trades", value.rows.length);
  return start + hour;
}

export async function runOnce(dir, {
  clock = Date.now,
  scrape = collect,
  fx = fetchRates,
  exchange = fetchPoe,
} = {}) {
  const { start, next } = claim(dir, clock);
  if (start < next) return next;

  const statePath = join(dir, "history.json");
  const latest = join(dir, "latest.json");
  const prior = await read(latest, null);
  if (prior !== null && (!publishable(prior) || prior.at > start)) {
    throw new Error("Invalid prior snapshot");
  }
  const state = await read(statePath, { entries: [], rates: [] });
  const [batch, updates, market] = await Promise.all([
    scrape(),
    fx(),
    exchange(state.exchange).catch(() => {
      console.warn("POE exchange unavailable");
      return null;
    }),
  ]);
  const now = clock();
  const fresh = fromBrowser(batch, now, start);
  const entries = state.entries.filter((r) =>
    r.at >= now - 72 * hour && r.at < start
  )
    .concat(fresh);
  const rates = updates.rates.concat(
    state.rates.filter((old) =>
      validRate(old, now) && !updates.rates.some((r) => r.symbol === old.symbol)
    ),
  );
  const board = assemble(
    batch,
    entries,
    rates,
    updates.rates,
    start,
    now,
    market?.data,
    prior,
  );
  if (!publishable(board)) {
    console.warn("No fresh market observations. Keeping the last snapshot.");
    return start + hour;
  }
  // Only normalized public observations go to disk. The server sees a complete board.
  await publish(statePath, {
    entries,
    rates,
    exchange: market ?? state.exchange,
  });
  await publish(latest, board);
  console.info(
    "Snapshot",
    new Date(now).toISOString(),
    "rates",
    updates.rates.length,
    "markets",
    JSON.stringify(batch.status),
  );
  return start + hour;
}

if (import.meta.main) {
  for (;;) {
    const timeout = setTimeout(() => {
      console.error("Collector deadline exceeded");
      process.exit(1);
    }, 8 * 60 * 1000);
    try {
      const [market, polygon] = await Promise.allSettled([
        runOnce("/data"),
        runGenso("/data"),
      ]);
      if (market.status === "rejected") throw market.reason;
      if (polygon.status === "rejected") {
        console.warn("Polygon unavailable. Keeping the last verified trades.");
      }
      const next = Math.min(
        market.value,
        polygon.status === "fulfilled" ? polygon.value : Infinity,
      );
      clearTimeout(timeout);
      await sleep(Math.max(1000, next - Date.now()));
    } catch {
      console.error("Collector failed. Keeping the last verified snapshot.");
      process.exit(1);
    }
  }
}
