import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { isIPv4 } from "node:net";
import { dirname, join } from "node:path";
import process from "node:process";
import { publishable } from "./schema.mjs";
import { validFx, validGenso } from "./genso-schema.mjs";
import { exchange, receive } from "./lab-link.mjs";
import { catalog } from "./genso-catalog.mjs";

const headers = {
  "Cache-Control": "private, no-store, max-age=0",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Robots-Tag": "noindex, nofollow",
  "Content-Security-Policy":
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
};
const types = {
  "/": ["index.html", "text/html"],
  "/app.js": ["app.js", "text/javascript"],
  "/genso.js": ["genso.js", "text/javascript"],
  "/style.css": ["style.css", "text/css"],
};

export async function gensoSnapshot(path) {
  const raw = await readFile(path, "utf8");
  if (raw.length > 4 * 1024 * 1024) throw new Error("Trades too large");
  const data = JSON.parse(raw);
  const now = Date.now();
  if (!validGenso(data, now)) throw new Error("Invalid trades");
  // Only short, item-local ordinals leave the server for counting distinct
  // recipients across filters. No wallet address or stable digest is exposed.
  const recipients = new Map(), names = {};
  const rows = data.rows.map(({ item, recipient, ...trade }) => {
    if (!recipients.has(item)) {
      recipients.set(item, new Map());
      if (Object.hasOwn(catalog, item)) names[item] = catalog[item];
    }
    const ids = recipients.get(item);
    if (!ids.has(recipient)) ids.set(recipient, ids.size + 1);
    return { ...trade, item, buyer: ids.get(recipient) };
  });
  const rate = validFx(data.rate, now) ? data.rate : null;
  return { at: data.at, through: data.through, rate, names, rows };
}

export async function snapshot(path) {
  const raw = await readFile(path, "utf8");
  if (raw.length > 256 * 1024) throw new Error("Snapshot too large");
  const board = JSON.parse(raw);
  if (!publishable(board) || board.at > Date.now() + 60000) {
    throw new Error("Invalid snapshot");
  }
  return JSON.stringify(board);
}

export async function handler({ cidr, hostname, path }) {
  const ip = cidr?.split("/")[0];
  if (!isIPv4(ip) || cidr !== ip + "/32" || !hostname) {
    throw new Error("Missing operator or host");
  }
  const mailbox = exchange();
  const assets = new Map();
  for (const [route, [file, type]] of Object.entries(types)) {
    assets.set(route, [await readFile(new URL(file, import.meta.url)), type]);
  }
  return async (req, res) => {
    const reply = (code, body = "", type = "text/plain", extra = {}) => {
      res.writeHead(code, {
        ...headers,
        ...extra,
        "Content-Type": type + "; charset=utf-8",
      });
      res.end(req.method === "HEAD" ? undefined : body);
    };
    if (
      req.headers.host !== hostname || req.headers["cf-connecting-ip"] !== ip ||
      req.headers["x-forwarded-proto"] !== "https"
    ) return reply(403);
    if (req.url === "/api/lab-link") return receive(req, mailbox, reply);
    if (!["GET", "HEAD"].includes(req.method)) return reply(405);
    const route = req.url.split("?", 1)[0];
    if (assets.has(route)) return reply(200, ...assets.get(route));
    try {
      if (route === "/api/genso") {
        const trades = await gensoSnapshot(join(dirname(path), "genso.json"));
        const etag = '"polygon-' + trades.through + "-" +
          (trades.rate?.at ?? 0) + '"';
        // The dashboard sends one tag. Cloudflare may weaken it on compression.
        const previous = req.headers["if-none-match"];
        return previous === etag || previous === "W/" + etag
          ? reply(304, "", "application/json", { ETag: etag })
          : reply(200, JSON.stringify(trades), "application/json", {
            ETag: etag,
          });
      }
      if (route !== "/api/market") return reply(404);
      return reply(200, await snapshot(path), "application/json");
    } catch {
      return reply(503, '{"error":503}', "application/json");
    }
  };
}

if (import.meta.main) {
  const path = "/data/latest.json";
  if (process.argv[2] === "--ready") {
    try {
      await snapshot(path);
    } catch {
      process.exitCode = 1;
    }
  } else {
    const serve = await handler({
      cidr: process.env.OPERATOR_CIDR,
      hostname: process.env.DASHBOARD_HOST,
      path,
    });
    createServer({ headersTimeout: 10000, requestTimeout: 15000 }, serve)
      .listen(8080, "0.0.0.0");
  }
}
