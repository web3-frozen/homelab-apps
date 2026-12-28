import { strict as assert } from "node:assert";
import {
  createHash,
  generateKeyPairSync,
  randomBytes,
  sign,
} from "node:crypto";
import { Readable } from "node:stream";
import { test } from "node:test";
import {
  cutoff,
  exchange,
  receive,
} from "../workloads/gamefi/app/lab-link.mjs";
import { handler } from "../workloads/gamefi/app/server.mjs";

const image =
  "16c85d1af695c27f7e78f69af5828cd62aa1094bad96ca9b3b9d69499b49db86";
const initial = "0".repeat(32);
const start = cutoff - 3_600_000;
const url = "/api/lab-link";
const headers = {
  host: "gamefi.example.com",
  "cf-connecting-ip": "192.0.2.17",
  "x-forwarded-proto": "https",
  "content-type": "application/octet-stream",
};

function participant(clock) {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const der = publicKey.export({ format: "der", type: "spki" });
  const pin = createHash("sha256").update(der).digest("hex");
  function message(verb, sid, ...args) {
    const data = [
      der.toString("hex"),
      "lab1",
      verb,
      String(Math.floor(clock() / 1000)),
      randomBytes(16).toString("hex"),
      sid,
      ...args,
    ].join(" ");
    return Buffer.from(
      sign(null, Buffer.from(data), privateKey).toString("hex") + " " + data,
    );
  }
  return { pin, message };
}

function lab() {
  let now = start;
  const clock = () => now;
  const admin = participant(clock);
  const api = exchange(admin.pin, clock);
  return {
    admin,
    vm: participant(clock),
    api,
    setTime(t) {
      now = t;
    },
  };
}

function roundTrip({ api, admin, vm }, mode) {
  const request = randomBytes(16).toString("hex");
  const write = admin.message("open", request, mode);
  const [status, sid] = api(write);
  assert.equal(status, 200);
  assert.match(sid, /^[0-9a-f]{32}$/);
  assert.deepEqual(api(write), [409]);
  assert.deepEqual(api(admin.message("open", request, mode)), [200, sid]);
  assert.deepEqual(api(admin.message("open", initial, mode)), [409]);
  const nonce = "17".repeat(16);
  const before = vm.message("probe", sid, nonce, image);
  assert.deepEqual(api(before), [425]);
  assert.deepEqual(api(admin.message("bind", sid, vm.pin)), [204]);
  assert.deepEqual(api(before), [409]);
  assert.deepEqual(api(admin.message("take", sid)), [204]);
  const probe = vm.message("probe", sid, nonce, image);
  assert.deepEqual(api(probe), [204]);
  assert.deepEqual(api(admin.message("take", sid)), [200, probe.toString()]);
  const retry = admin.message("take", sid);
  assert.deepEqual(api(retry), [200, probe.toString()]);
  assert.deepEqual(api(retry), [409]);
  assert.deepEqual(api(vm.message("read", sid)), [204]);
  const digest = mode === "echo" ? image : "31".repeat(32);
  const steps = mode === "echo" ? "0" : "6";
  const proof = "27".repeat(32);
  const reply = admin.message("reply", sid, nonce, digest, proof, steps, "208");
  assert.deepEqual(
    api(admin.message("reply", sid, nonce, digest, proof, "7", "208")),
    [409],
  );
  assert.deepEqual(
    api(admin.message("reply", sid, initial, digest, proof, steps, "1")),
    [409],
  );
  assert.deepEqual(
    api(admin.message("reply", sid, nonce, digest, proof, steps, "60000001")),
    [409],
  );
  assert.deepEqual(api(reply), [204]);
  assert.deepEqual(api(reply), [409]);
  assert.deepEqual(api(vm.message("read", sid)), [200, reply.toString()]);
  assert.deepEqual(api(admin.message("end", sid)), [204]);
  assert.deepEqual(api(vm.message("ack", sid, nonce, digest, "250")), [409]);
  const ack = vm.message("ack", sid, nonce, proof, "250");
  assert.deepEqual(api(ack), [204]);
  assert.deepEqual(api(admin.message("finish", sid, proof)), [409]);
  assert.deepEqual(api(admin.message("end", sid)), [200, ack.toString()]);
  const retryReceipt = admin.message("end", sid);
  assert.deepEqual(api(retryReceipt), [200, ack.toString()]);
  assert.deepEqual(api(retryReceipt), [409]);
  assert.deepEqual(api(admin.message("finish", sid, digest)), [409]);
  assert.deepEqual(api(admin.message("finish", sid, proof)), [204]);
  return write;
}

test("requires a completed echo before model and closes after the signed result", () => {
  const state = lab();
  const { admin, api } = state;
  assert.deepEqual(api(admin.message("open", initial, "model")), [409]);
  const stale = roundTrip(state, "echo");
  assert.deepEqual(api(stale), [409]);
  assert.deepEqual(api(admin.message("open", initial, "echo")), [409]);
  roundTrip(state, "model");
  assert.equal(api.closed(), true);
  assert.deepEqual(api(admin.message("open", initial, "echo")), [404]);
});

test("rejects altered, stale, wrong-role and arbitrary data without accepting a guest", () => {
  const { vm, admin, api, setTime } = lab();
  const open = admin.message("open", initial, "echo");
  assert.deepEqual(api(vm.message("open", initial, "echo")), [403]);
  const copy = Buffer.from(open);
  copy[2] ^= 1;
  for (
    const bad of [
      copy,
      open.subarray(0, 200),
      Buffer.alloc(561),
      Buffer.concat([open, Buffer.from("\n")]),
    ]
  ) {
    assert.deepEqual(api(bad), [403]);
  }
  setTime(start + 21000);
  assert.deepEqual(api(open), [403]);
  setTime(start - 21000);
  assert.deepEqual(api(open), [403]);
  setTime(start);
  assert.deepEqual(api(admin.message("open", initial, "command")), [400]);
  const [, sid] = api(open);
  assert.deepEqual(api(vm.message("bind", sid, vm.pin)), [403]);
  assert.deepEqual(api(vm.message("probe", sid, initial, image, "payload")), [
    403,
  ]);
  assert.deepEqual(api(admin.message("bind", sid, admin.pin)), [409]);
  assert.deepEqual(api(admin.message("bind", sid, vm.pin)), [204]);
  assert.deepEqual(api(admin.message("bind", sid, vm.pin)), [409]);
  assert.deepEqual(api(admin.message("read", sid)), [403]);
  assert.deepEqual(api(vm.message("probe", sid, initial, "35".repeat(32))), [
    409,
  ]);
  assert.deepEqual(api(vm.message("probe", sid, initial, image)), [204]);
  assert.deepEqual(api(vm.message("probe", sid, initial, image)), [409]);
  assert.deepEqual(api(vm.message("take", sid)), [403]);
  assert.deepEqual(api(vm.message("ack", sid, initial, image, "200")), [409]);
  setTime(start + 300000);
  assert.deepEqual(api(admin.message("take", sid)), [403]);
  setTime(cutoff - 299999);
  assert.deepEqual(api(admin.message("open", initial, "echo")), [409]);
  setTime(cutoff);
  assert.equal(api.closed(), true);
  assert.deepEqual(api(admin.message("open", initial, "echo")), [404]);
});

test("only fixed binary POST bodies, no credentials or browser origins", async () => {
  const { admin, api, setTime } = lab();
  const body = admin.message("open", initial, "echo");
  const submit = (changes = {}, method = "POST") => {
    const req = Readable.from([body.subarray(0, 10), body.subarray(10)]);
    req.method = method;
    req.headers = {
      ...headers,
      "content-length": String(body.length),
      ...changes,
    };
    return receive(req, api, (status) => status);
  };
  assert.equal(await submit({}, "GET"), 405);
  for (
    const h of [
      { "content-type": "text/plain" },
      { "content-length": "561" },
      { "content-length": "002" },
      { "content-length": "500" },
      { "content-length": "291" },
      { "content-encoding": "gzip" },
      { "transfer-encoding": "chunked" },
      { origin: "https://gamefi.example.com" },
      { cookie: "" },
      { authorization: "" },
    ]
  ) assert.equal(await submit(h), 400);
  assert.equal(await submit(), 200);
  setTime(cutoff);
  assert.equal(await submit(), 404);
});

test("existing host, HTTPS and operator checks precede the exact endpoint", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: start });
  const serve = await handler({
    cidr: "192.0.2.17/32",
    hostname: headers.host,
    path: "/unused",
  });
  async function send(path, overrides = {}) {
    const req = Readable.from([Buffer.alloc(310, 97)]);
    req.url = path;
    req.method = "POST";
    req.headers = { ...headers, "content-length": "310", ...overrides };
    let code;
    await serve(req, {
      writeHead(status, h) {
        assert.match(h["Cache-Control"], /no-store/);
        code = status;
      },
      end(data) {
        assert.equal(data, "");
      },
    });
    return code;
  }
  for (
    const denial of [
      { host: "other.example.com" },
      { "cf-connecting-ip": "192.0.2.18" },
      { "x-forwarded-proto": "http" },
      { "cf-connecting-ip": undefined, "x-forwarded-for": "192.0.2.17" },
    ]
  ) assert.equal(await send(url, denial), 403);
  assert.equal(await send(url, { "content-type": "text/plain" }), 400);
  assert.equal(await send(url), 403);
  for (
    const path of [
      url + "?",
      url + "/",
      "/lab-link.mjs",
      "/api/sync",
      "/api/market",
    ]
  ) {
    assert.equal(await send(path), 405);
  }
  t.mock.timers.setTime(cutoff);
  assert.equal(await send(url), 404);
});

test("flooded enrollment and read budgets cannot starve the final acknowledgement", () => {
  const { admin, vm, api } = lab();
  const [, id] = api(admin.message("open", initial, "echo"));
  for (let i = 0; i < 320; i++) {
    assert.deepEqual(api(vm.message("probe", id, initial, image)), [425]);
  }
  assert.deepEqual(api(vm.message("probe", id, initial, image)), [409]);
  assert.deepEqual(api(admin.message("bind", id, vm.pin)), [204]);
  for (let i = 0; i < 128; i++) {
    assert.deepEqual(api(admin.message("take", id)), [204]);
  }
  assert.deepEqual(api(admin.message("take", id)), [409]);
  assert.deepEqual(api(vm.message("probe", id, initial, image)), [204]);
  for (let i = 0; i < 300; i++) {
    assert.deepEqual(api(vm.message("read", id)), [204]);
  }
  assert.deepEqual(api(vm.message("read", id)), [409]);
  assert.equal(api(admin.message("take", id))[0], 200);
  assert.deepEqual(
    api(admin.message("reply", id, initial, image, image, "0", "55")),
    [204],
  );
  assert.deepEqual(api(vm.message("ack", id, initial, image, "480")), [409]);
  const [code, result] = api(vm.message("read", id));
  assert.equal(code, 200);
  assert.ok(result.includes("lab1 reply "));
  for (let i = 0; i < 96; i++) {
    assert.deepEqual(api(admin.message("end", id)), [204]);
  }
  assert.deepEqual(api(admin.message("end", id)), [409]);
  assert.deepEqual(api(vm.message("ack", id, initial, image, "480")), [204]);
  assert.equal(api(admin.message("end", id))[0], 200);
  assert.deepEqual(api(admin.message("finish", id, image)), [204]);
});

test("expiry of the one model lease does not authorize another model run", () => {
  const state = lab();
  const { admin, api, setTime } = state;
  roundTrip(state, "echo");
  assert.equal(api(admin.message("open", initial, "model"))[0], 200);
  setTime(start + 300001);
  assert.deepEqual(api(admin.message("open", initial, "model")), [409]);
});
