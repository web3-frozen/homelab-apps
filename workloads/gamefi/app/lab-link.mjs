// One signed, numeric lab exchange. No files, forwarding, device or URL inputs.
import { createHash, createPublicKey, randomBytes, verify } from "node:crypto";

// SHA-256 of the one-off controller public key. No signing material here.
const fingerprint =
  "e037189b40b16a0d4e54d80d9eaac7dcc32ce5e1c2ece36bb6fa0eb7a41d4fa1";
export const cutoff = Date.parse("2026-12-28T18:00:00Z");
const image =
  "16c85d1af695c27f7e78f69af5828cd62aa1094bad96ca9b3b9d69499b49db86";
const keyHex = /^302a300506032b6570032100[0-9a-f]{64}$/;
const short = /^[0-9a-f]{32}$/;
const full = /^[0-9a-f]{64}$/;
const commands = new Set(["open", "bind", "take", "reply", "end", "finish"]);
const guest = new Set(["probe", "read", "ack"]);
const millis = () => Date.now();
const ttl = 300_000;
// Independent, fixed budgets keep polling from crowding out the receipt.
const limits = {
  open: 4,
  enroll: 320,
  bind: 8,
  probe: 8,
  takeWait: 128,
  take: 8,
  reply: 8,
  readWait: 300,
  read: 8,
  ack: 8,
  endWait: 96,
  end: 8,
  finish: 8,
};

function admit(s, kind, salt) {
  if (s.seen.has(salt) || s.count[kind] >= limits[kind]) return false;
  s.seen.add(salt);
  s.count[kind] = (s.count[kind] ?? 0) + 1;
  return true;
}

function signed(raw, now) {
  // All variable fields are lower-case hex, decimal or fixed words.
  if (!Buffer.isBuffer(raw) || raw.length < 264 || raw.length > 560) {
    return null;
  }
  const wire = raw.toString("latin1");
  if (!/^[a-z0-9 ]+$/.test(wire)) return null;
  const [signature, spki, version, verb, tick, salt, id, ...args] = wire.split(
    " ",
  );
  if (
    !/^[0-9a-f]{128}$/.test(signature) || !keyHex.test(spki) ||
    version !== "lab1" || !(commands.has(verb) || guest.has(verb)) ||
    !/^[0-9]{10}$/.test(tick) || Math.abs(Number(tick) * 1000 - now) > 20000 ||
    !short.test(salt) || !short.test(id)
  ) return null;
  const der = Buffer.from(spki, "hex");
  const key = createPublicKey({ key: der, format: "der", type: "spki" });
  if (
    key.asymmetricKeyType !== "ed25519" ||
    !verify(null, raw.subarray(129), key, Buffer.from(signature, "hex"))
  ) return null;
  return {
    verb,
    id,
    args,
    salt,
    wire,
    pin: createHash("sha256").update(der).digest("hex"),
  };
}

// The fixed protocol accepts exactly one request and one numerical response.
// A fresh unpredictable id binds every operation to this process and lease.
export function exchange(pin = fingerprint, clock = millis) {
  if (!full.test(pin)) throw new TypeError("Invalid controller fingerprint");
  let session;
  let timer;
  // Bound even failed starts and remember their request IDs until the fixed cutoff.
  const starts = new Set();
  let complete = false;
  let echoed = false;
  let modelStarted = false;
  function clear() {
    clearTimeout(timer);
    session = undefined;
  }
  function transact(raw) {
    const now = clock();
    if (session && session.expires <= now) clear();
    if (complete || now >= cutoff) return [404];
    const req = signed(raw, now);
    if (!req) return [403];
    const { verb, id, args, salt, wire } = req;
    const controller = commands.has(verb);
    if (controller && req.pin !== pin) return [403];
    if (verb === "open") {
      if (
        args.length !== 1 ||
        !["model", "echo"].includes(args[0])
      ) {
        return [400];
      }
      // The signed session field of an open is the controller's request ID.
      // Return the same random lease on a freshly signed retry without
      // extending its deadline or allowing another model start.
      if (session) {
        if (
          session.request !== id || session.mode !== args[0] ||
          !admit(session, "open", salt)
        ) return [409];
        return [200, session.id];
      }
      if (starts.has(id) || starts.size >= 4 || now + ttl > cutoff) {
        return [409];
      }
      if (modelStarted || (args[0] === "model") !== echoed) return [409];
      if (args[0] === "model") modelStarted = true;
      starts.add(id);
      session = {
        id: randomBytes(16).toString("hex"),
        request: id,
        mode: args[0],
        expires: now + ttl,
        seen: new Set([salt]),
        count: Object.create(null),
      };
      timer = setTimeout(clear, ttl);
      timer.unref();
      return [200, session.id];
    }
    const s = session;
    if (!s || id !== s.id) return [403];
    if (!controller && !s.vm) {
      // This acknowledgement only allows the guest to publish its public
      // fingerprint via the protected runner. It cannot enroll itself.
      if (
        verb !== "probe" || req.pin === pin || args.length !== 2 ||
        !short.test(args[0]) || args[1] !== image
      ) return [403];
      return admit(s, "enroll", salt) ? [425] : [409];
    }
    if (!controller && req.pin !== s.vm) return [403];
    const waiting = (verb === "take" && !s.probe) ||
      (verb === "read" && !s.answer) || (verb === "end" && !s.ack);
    if (!admit(s, waiting ? verb + "Wait" : verb, salt)) return [409];
    if (verb === "bind") {
      if (s.vm || args.length !== 1 || !full.test(args[0]) || args[0] === pin) {
        return [409];
      }
      s.vm = args[0];
      return [204];
    }
    if (verb === "probe") {
      if (
        s.probe || args.length !== 2 || !short.test(args[0]) ||
        args[1] !== image
      ) return [409];
      s.nonce = args[0];
      s.probe = wire;
      return [204];
    }
    if (verb === "take" && !args.length) {
      if (!s.probe) return [204];
      // A fresh signed retry reads the same challenge, never a new one.
      s.taken = true;
      return [200, s.probe];
    }
    if (verb === "reply") {
      const [nonce, digest, proof, steps, micros] = args;
      if (
        !s.taken || s.answer || args.length !== 5 || nonce !== s.nonce ||
        !full.test(digest) || !full.test(proof) ||
        (s.mode === "echo"
          ? steps !== "0" || digest !== image
          : steps !== "6") ||
        !/^[1-9][0-9]{0,7}$/.test(micros) || Number(micros) > 60000000
      ) return [409];
      s.answer = wire;
      s.proof = proof;
      return [204];
    }
    if (verb === "read" && !args.length) {
      if (!s.probe || s.ack) return [409];
      if (!s.answer) return [204];
      s.read = true;
      return [200, s.answer];
    }
    if (verb === "ack") {
      if (
        !s.read || s.ack || args.length !== 3 || args[0] !== s.nonce ||
        args[1] !== s.proof || !/^[1-9][0-9]{0,4}$/.test(args[2]) ||
        Number(args[2]) > 65000
      ) return [409];
      s.ack = wire;
      return [204];
    }
    if (verb === "end" && !args.length) {
      if (!s.ack) return [204];
      s.delivered = true;
      return [200, s.ack];
    }
    // Only clear the signed receipt after the controller confirms delivery.
    if (verb === "finish") {
      if (!s.delivered || args.length !== 1 || args[0] !== s.proof) {
        return [409];
      }
      if (s.mode === "model") complete = true;
      else echoed = true;
      clear();
      return [204];
    }
    return [400];
  }
  transact.closed = () => complete || clock() >= cutoff;
  return transact;
}

// Called only after the parent server has checked host, TLS and operator IP.
export async function receive(req, transact, reply) {
  if (transact.closed()) return reply(404);
  if (req.method !== "POST") return reply(405);
  const h = req.headers;
  if (
    h["content-type"] !== "application/octet-stream" ||
    h["transfer-encoding"] ||
    h["content-encoding"] || "origin" in h || "cookie" in h ||
    "authorization" in h ||
    !/^[0-9]{3}$/.test(h["content-length"]) ||
    +h["content-length"] < 264 || +h["content-length"] > 560
  ) return reply(400);
  const parts = [];
  let length = 0;
  try {
    for await (const chunk of req) {
      length += chunk.length;
      if (length > +h["content-length"]) return reply(400);
      parts.push(chunk);
    }
    if (length !== +h["content-length"]) return reply(400);
    const [code, body] = transact(Buffer.concat(parts));
    return reply(code, body, "application/octet-stream");
  } catch {
    return reply(400);
  }
}
