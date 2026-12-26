import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { isIP, isIPv4 } from "node:net";
import process from "node:process";
import { publishable } from "./schema.mjs";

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
  "/style.css": ["style.css", "text/css"],
};

export async function snapshot(path) {
  const raw = await readFile(path, "utf8");
  if (raw.length > 256 * 1024) throw new Error("Snapshot too large");
  const board = JSON.parse(raw);
  if (!publishable(board) || board.at > Date.now() + 60000) {
    throw new Error("Invalid snapshot");
  }
  return JSON.stringify(board);
}

// Use an absolute UTC deadline so a restart never restarts the public test.
// Omitted or non-canonical settings leave the operator-only policy in place.
function inTestWindow(until, now) {
  if (!until || !Number.isSafeInteger(now)) return false;
  const end = Date.parse(until);
  return Number.isFinite(end) && new Date(end).toISOString() === until &&
    now >= end - 3600000 && now < end;
}

export async function handler(
  { cidr, hostname, path, publicTestUntil, clock = Date.now },
) {
  const ip = cidr?.split("/")[0];
  if (!isIPv4(ip) || cidr !== ip + "/32" || !hostname) {
    throw new Error("Missing operator or host");
  }
  const assets = new Map();
  for (const [route, [file, type]] of Object.entries(types)) {
    assets.set(route, [await readFile(new URL(file, import.meta.url)), type]);
  }
  return async (req, res) => {
    const reply = (code, body = "", type = "text/plain") => {
      res.writeHead(code, {
        ...headers,
        "Content-Type": type + "; charset=utf-8",
      });
      res.end(req.method === "HEAD" ? undefined : body);
    };
    const client = req.headers["cf-connecting-ip"];
    if (
      req.headers.host !== hostname ||
      req.headers["x-forwarded-proto"] !== "https" ||
      !isIP(client) ||
      (client !== ip && !inTestWindow(publicTestUntil, clock()))
    ) return reply(403);
    if (!["GET", "HEAD"].includes(req.method)) return reply(405);
    const route = req.url.split("?", 1)[0];
    if (assets.has(route)) return reply(200, ...assets.get(route));
    if (route !== "/api/market") return reply(404);
    try {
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
      publicTestUntil: process.env.PUBLIC_TEST_UNTIL,
      path,
    });
    createServer({ headersTimeout: 10000, requestTimeout: 15000 }, serve)
      .listen(8080, "0.0.0.0");
  }
}
