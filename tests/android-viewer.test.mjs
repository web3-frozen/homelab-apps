import { strict as assert } from "node:assert";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { deflateSync } from "node:zlib";
import { setImmediate } from "node:timers/promises";

const source = await readFile(new URL("../workloads/android/viewer.js", import.meta.url), "utf8");

async function display(t) {
  const events = {};
  const actions = [];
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
  let cleared = false;
  const canvas = getElementById("phone");
  Object.assign(canvas, {
    width: 540, height: 960, addEventListener,
    getBoundingClientRect: () => ({ top: 10, left: 10, width: 360, height: 640 }),
    setPointerCapture() {},
    getContext: () => ({
      createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      clearRect: () => { cleared = true; },
      putImageData: (image) => rendered.resolve(image.data.slice(0, 4)),
    }),
  });
  const sample = deflateSync(new Uint8Array(540 * 960 * 3).fill(91)).toString("base64");
  let stream;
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
          controller.enqueue(encoder.encode("ta:" + sample + "\n\n"));
          options.signal.addEventListener("abort", () => controller.close());
        },
      });
      return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
    }
    assert.equal(path, "/action");
    const cmd = JSON.parse(options.body);
    actions.push(cmd);
    if (cmd[0] === "close" || cmd[0] === "resume") {
      return Response.json({ private: cmd[0] === "close" });
    }
    return Response.json({ ok: true });
  }
  t.after(() => events.pagehide?.());
  const clock = { now: () => 1 };
  runInNewContext(source, {
    window: { addEventListener, DecompressionStream }, document, crypto, fetch,
    Response, Blob, Uint8Array, atob, DecompressionStream, TextDecoderStream,
    AbortController, AbortSignal, performance: clock, setTimeout, clearTimeout,
  }, { timeout: 1000 });
  assert.deepEqual(Array.from(await rendered.promise), [91, 91, 91, 255]);
  await setImmediate();
  assert.ok(stream);
  assert.equal(controls.cover.hidden, true);
  assert.deepEqual(actions, [["connect"]]);
  return { controls, events, document, buttons, actions, clock, concealed: () => cleared };
}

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
