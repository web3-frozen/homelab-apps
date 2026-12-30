import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { deflateSync } from "node:zlib";
import { setImmediate } from "node:timers/promises";

const source = await readFile(new URL("../workloads/android/viewer.js", import.meta.url), "utf8");

async function display(t, config = {}) {
  const events = {};
  const actions = [];
  const polls = [];
  const budgets = [];
  const controls = {};
  const buttons = ["store", "yuu", "back", "home", "wake"].map((action) => ({
    dataset: { action },
  }));
  function getElementById(name) {
    return controls[name] ??= { hidden: false };
  }
  function addEventListener(name, callback) {
    events[name] = callback;
  }
  const document = { getElementById, hidden: false, addEventListener, querySelectorAll: () => buttons };
  const rendered = Promise.withResolvers();
  const paints = [];
  let paintBuffer;
  const sample = (value) => deflateSync(new Uint8Array(540 * 960 * 3).fill(value)).toString("base64");
  const first = sample(91);
  let cleared = false;
  const canvas = getElementById("phone");
  Object.assign(canvas, {
    width: 540, height: 960, addEventListener,
    getBoundingClientRect: () => ({ top: 10, left: 10, width: 360, height: 640 }),
    setPointerCapture() {},
    getContext: () => ({
      createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      clearRect: () => { cleared = true; },
      putImageData(image) {
        if (paintBuffer) assert.equal(image.data, paintBuffer);
        paintBuffer = image.data;
        paints.push(image.data[0]);
        rendered.resolve(image.data.slice(0, 4));
      },
    }),
  });
  let stream;
  let endVideo;
  async function fetch(path, options) {
    assert.equal(options.method, "POST");
    assert.equal(options.mode, "same-origin");
    assert.equal(options.cache, "no-store");
    assert.equal(options.redirect, "error");
    assert.match(options.headers["X-Android-Tab"], /^[a-f0-9]{32}$/);
    if (path === "/video") {
      const body = new ReadableStream({
        start(controller) {
          stream = controller;
          const encoder = new TextEncoder();
          controller.enqueue(encoder.encode(": live\n\nda"));
          controller.enqueue(encoder.encode("ta:" + first + "\n\n"));
          const close = () => controller.close();
          options.signal.addEventListener("abort", close);
          endVideo = (expired = true) => {
            options.signal.removeEventListener("abort", close);
            if (expired) controller.enqueue(encoder.encode(": capture-expired\n\n"));
            close();
          };
        },
      });
      return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
    }
    assert.equal(path, "/action");
    const cmd = JSON.parse(options.body);
    actions.push(cmd);
    if (cmd[0] === "yuu-apk") return config.install();
    if (cmd[0] === "yuu-status") return config.packageStatus();
    if (cmd[0] === "yuu" && config.openYuu) return config.openYuu();
    if (cmd[0] === "close" || cmd[0] === "resume") {
      return Response.json({ private: cmd[0] === "close" });
    }
    return Response.json({ ok: true });
  }
  t.after(() => events.pagehide?.());
  const clock = { now: () => 1 };
  runInNewContext(source, {
    window: { addEventListener, DecompressionStream }, document, crypto, fetch,
    Response, Blob, Uint8Array: config.bytes ?? Uint8Array, atob,
    DecompressionStream: config.decoder ?? DecompressionStream, TextDecoderStream,
    AbortController, performance: clock, clearTimeout,
    AbortSignal: { timeout(ms) { budgets.push(ms); return AbortSignal.timeout(ms); } },
    setTimeout(fn, ms) {
      if (config.watchdog && ms === 15000) return config.watchdog(fn);
      if (ms === 2000) return polls.push(fn);
      return setTimeout(fn, ms);
    },
  }, { timeout: 1000 });
  assert.deepEqual(Array.from(await rendered.promise), [91, 91, 91, 255]);
  await setImmediate();
  assert.ok(stream);
  assert.equal(controls.cover.hidden, true);
  assert.deepEqual(actions, [["connect"]]);
  function burst(...values) {
    stream.enqueue(new TextEncoder().encode(values.map((v) => "data:" + sample(v) + "\n\n").join("")));
  }
  return { controls, events, document, buttons, actions, clock, paints, burst, paintBuffer,
    endVideo, polls, budgets, concealed: () => cleared };
}

test("skip stale frames, reuse the pixel buffer and wipe it on hide", { timeout: 5000 }, async (t) => {
  class LegacyBytes extends Uint8Array { static fromBase64 = undefined; }
  const { paints, burst, paintBuffer, events, document } = await display(t, { bytes: LegacyBytes });
  burst(100, 110, 120, 130);
  while (!paints.includes(130)) await setImmediate();
  assert.deepEqual(paints, [91, 130]);
  burst(140);
  document.hidden = true;
  events.visibilitychange();
  await setImmediate();
  assert.ok(paintBuffer.every((v) => v === 0));
  assert.equal(paints.length, 2);
});

test("a slow decode drops a superseded frame but continuous traffic still paints", { timeout: 5000 }, async (t) => {
  const gates = [null, Promise.withResolvers(), Promise.withResolvers()];
  const starts = gates.map(() => Promise.withResolvers());
  let count = 0;
  class DelayedDecoder {
    constructor(format) {
      const index = count++;
      const decoder = new DecompressionStream(format);
      if (!gates[index]) return decoder;
      const delay = new TransformStream({
        async transform(bytes, controller) {
          starts[index].resolve();
          await gates[index].promise;
          controller.enqueue(bytes);
        },
      });
      return { writable: decoder.writable, readable: decoder.readable.pipeThrough(delay) };
    }
  }
  const { paints, burst } = await display(t, { decoder: DelayedDecoder });
  burst(100);
  await starts[1].promise;
  burst(110, 120);
  await setImmediate();
  gates[1].resolve();
  await starts[2].promise;
  burst(130);
  await setImmediate();
  gates[2].resolve();
  while (!paints.includes(130)) await setImmediate();
  assert.deepEqual(paints, [91, 120, 130]);
  assert.equal(count, 4);
});

test("direct yuu install accepts no source and never retries a lost reply", { timeout: 5000 }, async (t) => {
  const { controls, actions } = await display(t, {
    install() { throw new Error("gone"); },
    packageStatus: () => Response.json({ yuu: true }),
  });
  assert.equal(await controls.install.onclick(), false);
  assert.match(controls.status.textContent, /未收到確認/);
  assert.deepEqual(actions, [["connect"], ["yuu-apk"]]);
  assert.equal(controls.install.disabled, false);
  assert.equal(await controls.install.onclick(), true);
  assert.deepEqual(actions.at(-1), ["yuu-status"]);
});

test("pending package checks cannot replay installation", { timeout: 5000 }, async (t) => {
  let installed = false;
  const { controls, actions, polls } = await display(t, {
    install: () => Response.json({ pending: true }),
    packageStatus: () => Response.json({ yuu: installed }),
  });
  assert.equal(await controls.install.onclick(), false);
  assert.match(controls.install.textContent, /檢查/);
  assert.equal(await controls.install.onclick(), false);
  installed = true;
  assert.equal(await controls.install.onclick(), true);
  assert.equal(controls.package.hidden, true);
  assert.equal(polls.length, 0);
  assert.deepEqual(actions, [["connect"], ["yuu-apk"], ["yuu-status"], ["yuu-status"]]);
});

test("a launch that lands on the launcher is not a successful yuu open", { timeout: 5000 }, async (t) => {
  const { buttons, controls } = await display(t, { openYuu: () => Response.json({ ok: false }) });
  assert.equal(await buttons[1].onclick(), false);
  assert.match(controls.status.textContent, /尚未確認 yuu 在前景/);
});

test("verified Android package confirmation hides the install control", { timeout: 5000 }, async (t) => {
  const { controls, actions } = await display(t, { install: () => Response.json({ yuu: true }) });
  await controls.install.onclick();
  assert.deepEqual(actions.at(-1), ["yuu-apk"]);
  assert.equal(controls.package.hidden, true);
  assert.match(controls.status.textContent, /已安裝/);
});

test("a visible operator can finish installing across video expiry and reconnect", { timeout: 5000 }, async (t) => {
  let remaining = 1;
  const { controls, actions, polls, endVideo, budgets, paints } = await display(t, {
    install: () => Response.json(remaining-- ? { downloading: true } : { yuu: true }),
  });
  await controls.install.onclick();
  assert.equal(controls.install.disabled, true);
  assert.equal(budgets.at(-1), 100000);
  endVideo();
  while (controls.cover.hidden) await setImmediate();
  assert.equal(controls.install.disabled, true);
  void controls.retry.onclick();
  while (paints.length < 2) await setImmediate();
  polls.shift()();
  await setImmediate();
  assert.deepEqual(actions, [["connect"], ["yuu-apk"], ["connect"], ["yuu-apk"]]);
  assert.equal(controls.package.hidden, true);
  assert.equal(polls.length, 0);
});

test("a slow APK action can hold the heartbeat lock only until its deadline", { timeout: 5000 }, async (t) => {
  const reply = Promise.withResolvers();
  let watchdog;
  const { controls, clock, polls } = await display(t, {
    install: () => reply.promise,
    watchdog(fn) { watchdog = fn; },
  });
  const pending = controls.install.onclick();
  const first = watchdog;
  clock.now = () => 16000;
  watchdog();
  await setImmediate();
  assert.equal(controls.cover.hidden, true);
  assert.equal(controls.install.disabled, true);
  clock.now = () => 100002;
  first();
  await setImmediate();
  assert.equal(controls.cover.hidden, false);
  reply.resolve(Response.json({ downloading: true }));
  await pending;
  assert.equal(polls.length, 0);
});

test("unexpected EOF cancels all remaining install requests", { timeout: 5000 }, async (t) => {
  const { controls, actions, polls, endVideo } = await display(t, {
    install: () => Response.json({ downloading: true }),
  });
  await controls.install.onclick();
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  polls.shift()();
  await setImmediate();
  assert.deepEqual(actions, [["connect"], ["yuu-apk"]]);
  assert.equal(controls.install.disabled, false);
  assert.equal(polls.length, 0);
});

test("hiding the tab after video expiry cancels all remaining install requests", { timeout: 5000 }, async (t) => {
  const { controls, actions, polls, events, document, endVideo } = await display(t, {
    install: () => Response.json({ downloading: true }),
  });
  await controls.install.onclick();
  endVideo();
  while (controls.cover.hidden) await setImmediate();
  document.hidden = true;
  events.visibilitychange();
  document.hidden = false;
  polls.shift()();
  await setImmediate();
  assert.deepEqual(actions, [["connect"], ["yuu-apk"]]);
  assert.equal(controls.install.disabled, false);
  assert.equal(polls.length, 0);
});

test("quick scrolls shorten the replay and long presses keep their duration", { timeout: 5000 }, async (t) => {
  const { events, actions, clock } = await display(t);
  const event = { pointerId: 7, isPrimary: true, button: 0, clientX: 190, clientY: 330 };
  events.pointerdown(event);
  clock.now = () => 301;
  events.pointerup({ ...event, clientY: 170 });
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["swipe", 360, 640, 360, 320, 165]);
  events.pointerdown(event);
  clock.now = () => 1021;
  events.pointerup(event);
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["swipe", 360, 640, 360, 640, 720]);
});

test("live display maps taps, clamps swipes and clears when hidden", { timeout: 5000 }, async (t) => {
  const { events, document, controls, actions, clock, buttons, concealed } = await display(t);
  const event = { pointerId: 5, isPrimary: true, button: 0, clientX: 190, clientY: 330 };
  events.pointerdown(event);
  events.pointerup(event);
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["tap", 360, 640]);
  events.pointerdown(event);
  clock.now = () => 4001;
  events.pointerup({ ...event, clientX: -20, clientY: 850 });
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["swipe", 360, 640, 0, 1279, 3000]);
  await buttons[0].onclick();
  assert.deepEqual(actions.at(-1), ["store"]);
  document.hidden = true;
  events.visibilitychange();
  assert.equal(controls.cover.hidden, false);
  assert.ok(concealed());
  events.pointerdown(event);
  events.pointerup(event);
  assert.deepEqual(actions.at(-1), ["store"]);
  assert.ok(!("keydown" in events || "paste" in events));
});

test("handing back to the agent needs a second deliberate click", { timeout: 5000 }, async (t) => {
  const { controls, actions, concealed } = await display(t);
  controls.resume.onclick();
  assert.equal(controls.confirm.hidden, false);
  controls.cancel.onclick();
  assert.equal(controls.confirm.hidden, true);
  assert.deepEqual(actions, [["connect"]]);
  controls.resume.onclick();
  await controls.allow.onclick();
  assert.deepEqual(actions.at(-1), ["resume"]);
  assert.equal(controls.finish.hidden, true);
  assert.ok(concealed());
  assert.match(controls.badge.textContent, /已恢復/);
});

test("ending a session never resumes control", { timeout: 5000 }, async (t) => {
  const { controls, actions, concealed } = await display(t);
  await controls.close.onclick();
  assert.deepEqual(actions, [["connect"], ["close"]]);
  assert.ok(concealed());
  assert.match(controls.badge.textContent, /已暫停/);
});
