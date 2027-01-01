import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { deflateSync } from "node:zlib";
import { setImmediate } from "node:timers/promises";

const source = await readFile(new URL("../workloads/android/viewer.js", import.meta.url), "utf8");
const confirmation = "x".repeat(32);

async function display(t, config = {}) {
  const physical = Boolean(config.physical);
  const frameWidth = physical ? 400 : 540;
  const frameHeight = physical ? 890 : 960;
  const events = {};
  const actions = [];
  const polls = [];
  const budgets = [];
  const controls = {};
  const buttons = ["store", "yuu", "back", "home", "wake"].map((action) => ({
    dataset: { action },
  }));
  function getElementById(name) {
    if (physical && (name === "install" || name === "package")) return null;
    return controls[name] ??= { hidden: false };
  }
  function addEventListener(name, callback) {
    events[name] = callback;
  }
  const document = {
    getElementById, hidden: false, addEventListener, querySelectorAll: () => buttons,
    ...(physical ? { body: { dataset: { backend: "seeker" } } } : {}),
  };
  getElementById("finish").hidden = false;
  for (const id of ["screen", "confirm", "controls", "retry"]) getElementById(id).hidden = true;
  const rendered = Promise.withResolvers();
  const paints = [];
  let paintBuffer;
  const sample = (value) => deflateSync(new Uint8Array(frameWidth * frameHeight * 3).fill(value)).toString("base64");
  const first = sample(91);
  let cleared = false;
  const canvas = getElementById("phone");
  Object.assign(canvas, {
    width: frameWidth, height: frameHeight, addEventListener,
    dataset: config.canvasDataset ?? (physical ? { touchWidth: "1200", touchHeight: "2670" } : undefined),
    getBoundingClientRect: () => config.box ?? (physical
      ? { top: 10, left: 10, width: 200, height: 445 }
      : { top: 10, left: 10, width: 360, height: 640 }),
    setPointerCapture() {},
    getContext: () => config.noCanvas ? null : ({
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
      if (config.landing) assert.fail("Handoff must not start a video");
      const body = new ReadableStream({
        start(controller) {
          stream = controller;
          const encoder = new TextEncoder();
          controller.enqueue(encoder.encode(": live\n\nda"));
          controller.enqueue(encoder.encode("ta:" + (physical ? "0123456789abcdef," : "") + first + "\n\n"));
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
    if (cmd[0] === "prepare-resume") return config.prepare?.() ?? Response.json({ confirmation });
    if (cmd[0] === "cancel-resume") {
      assert.equal(options.keepalive, true);
      return config.cancel?.() ?? Response.json({ cancelled: true });
    }
    if (cmd[0] === "ready") return config.ready?.(options.signal) ?? Response.json({ ready: true });
    if (cmd[0] === "connect") {
      if (actions.length > 1 && config.reconnect) return config.reconnect(options.signal);
      return Response.json({ yuu: false });
    }
    if (cmd[0] === "yuu-apk") return config.install();
    if (cmd[0] === "yuu-status") return config.packageStatus();
    if (cmd[0] === "yuu" && config.openYuu) return config.openYuu();
    if (cmd[0] === "close" && config.close) return config.close();
    if (cmd[0] === "resume" && config.resume) return config.resume();
    if (cmd[0] === "close" || cmd[0] === "resume") {
      return Response.json({ private: cmd[0] === "close" });
    }
    return Response.json({ ok: true });
  }
  t.after(() => events.pagehide?.());
  const clock = { now: () => 1 };
  runInNewContext(source, {
    window: { addEventListener, DecompressionStream, location: { reload: config.reload } },
    document, crypto, fetch,
    Response, Blob, Uint8Array: config.bytes ?? Uint8Array, atob,
    DecompressionStream: config.decoder ?? DecompressionStream, TextDecoderStream,
    AbortController, performance: clock, clearTimeout,
    AbortSignal: { timeout(ms) { budgets.push(ms); return AbortSignal.timeout(ms); } },
    setTimeout(fn, ms) {
      if (ms === 1000) {
        if (config.enableConsent) return config.enableConsent(fn);
        fn();
        return;
      }
      if (config.watchdog && ms === 15000) return config.watchdog(fn);
      if (config.wait && ms === 4000) return config.wait(fn);
      if (config.deadline && ms === 120000) return config.deadline(fn);
      if (ms === 2000 || ms === 500) return polls.push(fn);
      return setTimeout(fn, ms);
    },
  }, { timeout: 1000 });
  assert.deepEqual(actions, []);
  if (config.landing) return { controls, events, document, actions, paints };
  void controls.start.onclick();
  assert.deepEqual(Array.from(await rendered.promise), [91, 91, 91, 255]);
  await setImmediate();
  assert.ok(stream);
  assert.equal(controls.cover.hidden, true);
  assert.deepEqual(actions, [["connect"]]);
  function burst(...values) {
    stream.enqueue(new TextEncoder().encode(values.map((v) => "data:" + sample(v) + "\n\n").join("")));
  }
  const invalidate = () => stream.enqueue(new TextEncoder().encode(": view changed\n\n"));
  return { controls, events, document, buttons, actions, clock, paints, burst, paintBuffer, invalidate,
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
  const ready = Promise.withResolvers();
  const { controls, actions, polls, endVideo, budgets, paints } = await display(t, {
    ready: () => ready.promise,
    install: () => Response.json(remaining-- ? { downloading: true } : { yuu: true }),
  });
  await controls.install.onclick();
  assert.equal(controls.install.disabled, true);
  assert.equal(budgets.at(-1), 100000);
  endVideo();
  while (controls.cover.hidden) await setImmediate();
  assert.match(controls.reason.textContent, /2 分鐘/);
  assert.equal(controls.install.disabled, true);
  void controls.retry.onclick();
  polls.shift()();
  assert.equal(polls.length, 1);
  assert.deepEqual(actions, [["connect"], ["yuu-apk"], ["ready"]]);
  ready.resolve(Response.json({ ready: true }));
  while (paints.length < 2) await setImmediate();
  polls.shift()();
  await setImmediate();
  assert.deepEqual(actions, [["connect"], ["yuu-apk"], ["ready"], ["connect"], ["yuu-apk"]]);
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

test("one reconnect waits through a reboot without replaying the last tap", { timeout: 5000 }, async (t) => {
  const steps = [new TypeError("disconnected"), new Response(null, { status: 503 }),
    Response.json({ ready: false }), Response.json({ ready: true })];
  const waits = [];
  const { controls, events, endVideo, paints, actions, paintBuffer } = await display(t, {
    ready() {
      const step = steps.shift();
      if (step instanceof Error) throw step;
      return step;
    },
    wait: fn => waits.push(fn),
  });
  const tap = { pointerId: 1, isPrimary: true, button: 0, clientX: 190, clientY: 330 };
  events.pointerdown(tap);
  events.pointerup(tap);
  await setImmediate();
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  assert.match(controls.reason.textContent, /中斷/);
  assert.ok(paintBuffer.every(value => !value));
  assert.equal(controls.retry.hidden, false);
  void controls.retry.onclick();
  void controls.retry.onclick();
  for (let i = 0; i < 3; i++) {
    await setImmediate();
    assert.equal(waits.length, 1);
    assert.match(controls.reason.textContent, /等候/);
    assert.equal(controls.retry.hidden, true);
    assert.equal(controls.controls.hidden, true);
    waits.shift()();
  }
  while (paints.length < 2) await setImmediate();
  assert.deepEqual(actions, [["connect"], ["tap", 360, 640],
    ["ready"], ["ready"], ["ready"], ["ready"], ["connect"]]);
  assert.equal(controls.cover.hidden, true);
});

for (const stop of ["hide", "close", "timeout"]) {
  test("a late ready reply cannot reconnect after " + stop, { timeout: 5000 }, async (t) => {
    let deadline, signal;
    const pending = Promise.withResolvers();
    const { controls, document, events, endVideo, actions, paints } = await display(t, {
      ready(s) { signal = s; return pending.promise; },
      deadline(fn) { deadline = fn; },
    });
    endVideo(false);
    while (controls.cover.hidden) await setImmediate();
    const retry = controls.retry.onclick();
    await setImmediate();
    assert.equal(signal.aborted, false);
    if (stop === "hide") {
      document.hidden = true;
      events.visibilitychange();
      document.hidden = false;
    } else if (stop === "close") {
      await controls.close.onclick();
    } else {
      deadline();
    }
    assert.equal(signal.aborted, true);
    pending.resolve(Response.json({ ready: true }));
    await retry;
    assert.deepEqual(actions, [["connect"], ["ready"], ...(stop === "close" ? [["close"]] : [])]);
    assert.deepEqual(paints, [91]);
    assert.equal(controls.cover.hidden, false);
    assert.equal(controls.retry.hidden, stop === "close");
    if (stop === "timeout") assert.match(controls.reason.textContent, /未能連接/);
  });
}

test("the deadline ends the wait immediately between boot checks", { timeout: 5000 }, async (t) => {
  let deadline;
  const waiting = Promise.withResolvers();
  const { controls, endVideo, actions } = await display(t, {
    ready: () => Response.json({ ready: false }),
    wait: fn => waiting.resolve(fn),
    deadline(fn) { deadline = fn; },
  });
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  const retry = controls.retry.onclick();
  const oldTimer = await waiting.promise;
  deadline();
  await setImmediate();
  assert.equal(controls.retry.hidden, false);
  assert.match(controls.reason.textContent, /未能連接/);
  oldTimer();
  await retry;
  assert.deepEqual(actions, [["connect"], ["ready"]]);
});

for (const phase of ["ready", "reconnect"]) {
  test("denied " + phase + " explains the session without retrying", { timeout: 5000 }, async (t) => {
    let reloads = 0;
    const { controls, document, events, endVideo, actions } = await display(t, {
      [phase]: () => new Response(null, { status: 403 }),
      reload() { reloads++; },
    });
    endVideo(false);
    while (controls.cover.hidden) await setImmediate();
    await controls.retry.onclick();
    assert.match(controls.reason.textContent, /T3/);
    assert.equal(controls.retry.hidden, false);
    assert.equal(controls.resume.hidden, false);
    assert.equal(reloads, 0);
    document.hidden = true;
    events.visibilitychange();
    document.hidden = false;
    assert.match(controls.retry.textContent, /重新整理/);
    assert.equal(controls.resume.hidden, false);
    await controls.retry.onclick();
    assert.equal(reloads, 1);
    assert.deepEqual(actions, [["connect"], ["ready"], ...(phase === "ready" ? [] : [["connect"]])]);
  });
}

test("close cancels a pending wake and a late reply cannot reveal the screen", { timeout: 5000 }, async (t) => {
  const pending = Promise.withResolvers();
  const started = Promise.withResolvers();
  const { controls, endVideo, actions, paints, paintBuffer } = await display(t, {
    reconnect(signal) { started.resolve(signal); return pending.promise; },
  });
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  const retry = controls.retry.onclick();
  const signal = await started.promise;
  await controls.close.onclick();
  pending.resolve(Response.json({ yuu: true }));
  await setImmediate();
  assert.equal(signal.aborted, true);
  await retry;
  assert.deepEqual(actions, [["connect"], ["ready"], ["connect"], ["close"]]);
  assert.deepEqual(paints, [91]);
  assert.ok(paintBuffer.every(value => !value));
  assert.equal(controls.cover.hidden, false);
  assert.equal(controls.retry.hidden, true);
  assert.equal(controls.finish.hidden, true);
  assert.match(controls.reason.textContent, /操作已結束/);
});

test("a lost wake response stops the reconnect without sending it twice", { timeout: 5000 }, async (t) => {
  const { controls, endVideo, actions } = await display(t, {
    reconnect() { throw new Error("lost reply"); },
  });
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  await controls.retry.onclick();
  assert.match(controls.reason.textContent, /未能連接/);
  assert.equal(controls.retry.hidden, false);
  assert.equal(controls.retry.disabled, false);
  assert.deepEqual(actions, [["connect"], ["ready"], ["connect"]]);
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

test("a double click or held pointer cannot accept an offer, even after cancellation", async (t) => {
  const enable = [];
  const { controls, actions } = await display(t, {
    landing: true, enableConsent: (callback) => enable.push(callback),
  });
  await controls.resume.onclick();
  assert.equal(controls.allow.disabled, true);
  await controls.allow.onclick({ detail: 2 });
  await controls.cancel.onclick();
  await controls.resume.onclick();
  enable[0]();
  assert.equal(controls.allow.disabled, true);
  controls.allow.onpointerdown({ button: 0, isPrimary: true });
  enable[1]();
  assert.equal(controls.allow.disabled, false);
  await controls.allow.onclick({ detail: 1 });
  controls.allow.onpointerdown({ button: 0, isPrimary: true });
  await controls.allow.onclick({ detail: 2 });
  assert.deepEqual(actions, [["prepare-resume"], ["cancel-resume", confirmation], ["prepare-resume"]]);
  // Keyboard activation after the warning is a deliberate new action.
  await controls.allow.onclick({ detail: 0 });
  assert.deepEqual(actions.at(-1), ["resume", confirmation]);
});

test("the private landing can hand off without a wake, yuu launch or video", async (t) => {
  const { controls, actions, paints } = await display(t, { landing: true, noCanvas: true });
  assert.equal(controls.screen.hidden, true);
  await controls.allow.onclick();
  assert.deepEqual(actions, []);
  await controls.resume.onclick();
  assert.equal(controls.confirm.hidden, false);
  assert.deepEqual(actions, [["prepare-resume"]]);
  await controls.allow.onclick();
  await controls.allow.onclick();
  assert.deepEqual(actions, [["prepare-resume"], ["resume", confirmation]]);
  assert.deepEqual(paints, []);
  assert.match(controls.badge.textContent, /已恢復/);
});

for (const stage of ["preparing", "confirming"]) {
  test("hide cancels an unsubmitted handoff while " + stage, async (t) => {
    const prepared = Promise.withResolvers();
    const { controls, actions, events, document } = await display(t, {
      landing: true, prepare: () => prepared.promise,
    });
    const pending = controls.resume.onclick();
    if (stage === "confirming") {
      prepared.resolve(Response.json({ confirmation }));
      await pending;
    }
    document.hidden = true;
    events.visibilitychange();
    document.hidden = false;
    if (stage === "preparing") prepared.resolve(Response.json({ confirmation }));
    await pending;
    assert.equal(controls.confirm.hidden, true);
    await controls.allow.onclick();
    assert.deepEqual(actions, [["prepare-resume"], ["cancel-resume", confirmation]]);
  });
}

test("display waits for cancellation and old capture to finish", { timeout: 5000 }, async (t) => {
  const cancelled = Promise.withResolvers();
  const { controls, actions } = await display(t, { cancel: () => cancelled.promise });
  await controls.resume.onclick();
  const pending = controls.cancel.onclick();
  assert.equal(controls.start.disabled, true);
  void controls.start.onclick();
  assert.deepEqual(actions, [["connect"], ["prepare-resume"], ["cancel-resume", confirmation]]);
  cancelled.resolve(Response.json({ cancelled: true }));
  await pending;
  assert.equal(controls.start.disabled, false);
  void controls.start.onclick();
  while (!controls.cover.hidden) await setImmediate();
  assert.deepEqual(actions.slice(3), [["ready"], ["connect"]]);
});

test("an offline handoff allows fresh consent, without replay or video", async (t) => {
  let attempts = 0;
  const { controls, actions } = await display(t, {
    landing: true, resume: () => ++attempts === 1
      ? new Response(null, { status: 503 }) : Response.json({ private: false }),
  });
  await controls.resume.onclick();
  await controls.allow.onclick();
  assert.equal(controls.finish.hidden, false);
  assert.equal(controls.resume.hidden, false);
  assert.equal(controls.confirm.hidden, true);
  assert.match(controls.badge.textContent, /未確認/);
  await controls.allow.onclick();
  assert.equal(attempts, 1);
  await controls.resume.onclick();
  await controls.allow.onclick();
  assert.deepEqual(actions, [
    ["prepare-resume"], ["resume", confirmation],
    ["prepare-resume"], ["resume", confirmation],
  ]);
  assert.match(controls.badge.textContent, /已恢復/);
});

test("a dropped video still offers consent without a reconnect", async (t) => {
  const { controls, actions, endVideo, paintBuffer } = await display(t);
  endVideo(false);
  while (controls.cover.hidden) await setImmediate();
  assert.equal(controls.resume.hidden, false);
  await controls.resume.onclick();
  assert.ok(paintBuffer.every((v) => v === 0));
  await controls.allow.onclick();
  assert.deepEqual(actions, [["connect"], ["prepare-resume"], ["resume", confirmation]]);
});

test("a lost handoff result is never replayed and never claims success", async (t) => {
  const { controls, actions } = await display(t, {
    landing: true, resume: () => { throw new TypeError("disconnected"); },
  });
  await controls.resume.onclick();
  await controls.allow.onclick();
  await controls.allow.onclick();
  assert.deepEqual(actions, [["prepare-resume"], ["resume", confirmation]]);
  assert.match(controls.badge.textContent, /未確認/);
  assert.match(controls.status.textContent, /pause/);
});

test("handing back to the agent needs a second deliberate click", { timeout: 5000 }, async (t) => {
  const { controls, actions, concealed } = await display(t);
  await controls.resume.onclick();
  assert.equal(controls.confirm.hidden, false);
  await controls.cancel.onclick();
  assert.equal(controls.confirm.hidden, true);
  await controls.allow.onclick();
  assert.deepEqual(actions, [["connect"], ["prepare-resume"], ["cancel-resume", confirmation]]);
  await controls.resume.onclick();
  await controls.allow.onclick();
  assert.deepEqual(actions.at(-1), ["resume", confirmation]);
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

test("a confirmed handover excludes close until its reply", { timeout: 5000 }, async (t) => {
  const reply = Promise.withResolvers();
  const { controls, actions } = await display(t, { resume: () => reply.promise });
  await controls.resume.onclick();
  const pending = controls.allow.onclick();
  assert.equal(controls.close.disabled, true);
  await controls.close.onclick();
  assert.deepEqual(actions, [["connect"], ["prepare-resume"], ["resume", confirmation]]);
  reply.resolve(new Response(null, { status: 403 }));
  await pending;
  assert.equal(controls.close.disabled, false);
  await controls.close.onclick();
  assert.deepEqual(actions, [["connect"], ["prepare-resume"], ["resume", confirmation], ["close"]]);
});

test("end clears live pixels immediately even when another action and close are pending", { timeout: 5000 }, async (t) => {
  const launch = Promise.withResolvers();
  const close = Promise.withResolvers();
  const { buttons, controls, actions, paintBuffer, concealed } = await display(t, {
    openYuu: () => launch.promise, close: () => close.promise,
  });
  const opening = buttons[1].onclick();
  const ending = controls.close.onclick();
  assert.ok(concealed());
  assert.ok(paintBuffer.every(value => !value));
  assert.equal(controls.finish.hidden, true);
  assert.equal(controls.retry.hidden, true);
  await controls.close.onclick();
  close.reject(new TypeError("disconnected"));
  await ending;
  launch.resolve(Response.json({ ok: true }));
  await opening;
  assert.match(controls.reason.textContent, /未能確認/);
  assert.doesNotMatch(controls.status.textContent, /已連接/);
  assert.deepEqual(actions, [["connect"], ["yuu"], ["close"]]);
});

test("seeker renders 400x890 and maps portrait touches to 1200x2670 without sideload UI", { timeout: 5000 }, async (t) => {
  const { controls, events, actions, clock, document, invalidate, paintBuffer } = await display(t, { physical: true });
  assert.equal(document.getElementById("install"), null);
  assert.equal(document.getElementById("package"), null);
  assert.equal(controls.install, undefined);
  assert.equal(controls.package, undefined);
  assert.match(controls.status.textContent, /未偵測到 yuu/);
  assert.doesNotMatch(controls.status.textContent, /Aptoide|APK|安裝/);
  const point = { pointerId: 9, isPrimary: true, button: 0, clientX: 60, clientY: 105 };
  events.pointerdown(point);
  events.pointerup(point);
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["tap", 300, 570, "0123456789abcdef"]);
  events.pointerdown(point);
  clock.now = () => 4001;
  events.pointerup({ ...point, clientX: 999, clientY: -50 });
  await setImmediate();
  assert.deepEqual(actions.at(-1), ["swipe", 300, 570, 1199, 0, 3000, "0123456789abcdef"]);
  const previous = actions.length;
  events.pointerdown(point);
  invalidate();
  await setImmediate();
  events.pointerup(point);
  events.pointerdown(point);
  events.pointerup(point);
  await setImmediate();
  assert.equal(actions.length, previous);
  assert.ok(paintBuffer.every((value) => value === 0));
  assert.deepEqual(actions.filter(([name]) => name === "yuu-apk" || name === "yuu-status"), []);
});
