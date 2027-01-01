// Optional integration test with an installed Playwright Firefox. All content
// is synthetic. The loopback server has no credentials, ADB or upstream URL.
import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const { firefox } = createRequire(import.meta.url)("playwright");
const read = (file) => readFile(new URL("../workloads/android/" + file, import.meta.url), "utf8");

for (const backend of ["emulator", "seeker"]) {
test(`Firefox sends the exact origin and renders a live ${backend} touch surface`, { timeout: 30000 }, async (t) => {
  const [js, python] = await Promise.all(["viewer.js", "viewer.py"].map(read));
  const html = execFileSync("python3", ["-I", "-B", "-S", "-c",
    "import sys; sys.path.insert(0, sys.argv[1]); import viewer; sys.stdout.buffer.write(viewer.render_page())",
    fileURLToPath(new URL("../workloads/android/", import.meta.url))],
    { env: { PATH: process.env.PATH, ANDROID_BACKEND: backend } });
  const physical = backend === "seeker";
  const policy = python.match(/"Referrer-Policy", "([^"]+)"/)[1];
  const csp = python.match(/"Content-Security-Policy",\s*"([^"]+)"/)[1];
  const packed = deflateSync(new Uint8Array((physical ? 400 * 890 : 540 * 960) * 3).fill(91)).toString("base64");
  const calls = [];
  const rejected = [];
  const confirmation = "x".repeat(32);
  let video;
  let offline = true;
  const server = createServer(async (req, res) => {
    res.setHeader("Referrer-Policy", policy);
    res.setHeader("Content-Security-Policy", csp);
    if (req.url === "/") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      return res.end(html);
    }
    if (req.url === "/viewer.js") {
      res.writeHead(200, { "Content-Type": "text/javascript" });
      return res.end(js);
    }
    if (req.method !== "POST" || !["/video", "/action"].includes(req.url)) {
      return res.writeHead(404).end();
    }
    if (req.headers.origin !== origin || req.headers["x-android-operator"] !== "1" ||
        !/^[0-9a-f]{32}$/.test(req.headers["x-android-tab"])) {
      rejected.push(req.url);
      return res.writeHead(403).end();
    }
    if (req.url === "/video") {
      video = res;
      res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store" });
      res.write(": connected\n\ndata:" + (physical ? "0123456789abcdef," : "") + packed + "\n\n");
      return;
    }
    let body = "";
    for await (const chunk of req) body += chunk;
    const cmd = JSON.parse(body);
    calls.push(cmd);
    if (cmd[0] === "ready" && offline) {
      offline = false;
      return res.writeHead(503).end();
    }
    res.writeHead(200, { "Content-Type": "application/json" });
    if (cmd[0] === "prepare-resume") return res.end(JSON.stringify({ confirmation }));
    if (cmd[0] === "cancel-resume") return res.end(JSON.stringify({ cancelled: true }));
    if (cmd[0] === "ready") return res.end(JSON.stringify({ ready: true }));
    if (cmd[0] === "connect") return res.end(JSON.stringify({ yuu: false }));
    if (cmd[0] === "yuu-apk") return res.end(JSON.stringify({ pending: true }));
    if (cmd[0] === "yuu-status") return res.end(JSON.stringify({ yuu: true }));
    if (cmd[0] === "yuu") return res.end(JSON.stringify({ ok: false }));
    res.end(JSON.stringify(cmd[0] === "resume" ? { private: false } : { ok: true }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  t.after(() => { server.closeAllConnections(); server.close(); });
  const browser = await firefox.launch({ headless: true });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  page.setDefaultTimeout(8000);
  await page.route("**/*", (route) => new URL(route.request().url()).origin === origin
    ? route.continue() : route.abort());
  await page.goto(origin);
  await page.setViewportSize({ width: 360, height: 640 });
  assert.equal(await page.locator("#phone").isVisible(), false);
  assert.deepEqual(calls, []);
  const handoff = await page.getByRole("button", { name: "交給 Agent" }).boundingBox();
  // The old layout put the grant button under this point on the second click.
  const x = handoff.x + handoff.width * 0.75;
  const y = handoff.y + handoff.height / 2;
  await page.mouse.dblclick(x, y, { delay: 120 });
  assert.deepEqual(calls, [["prepare-resume"]]);
  await page.locator("#warning").waitFor();
  assert.ok(await page.locator("#allow").isDisabled());
  assert.deepEqual(calls, [["prepare-resume"]]);
  const confirm = await page.locator("#allow").boundingBox();
  assert.ok(confirm.x >= 0 && confirm.x + confirm.width <= 360);
  assert.ok(confirm.y >= 0 && confirm.y + confirm.height <= 640);
  assert.ok(x < confirm.x || x > confirm.x + confirm.width ||
    y < confirm.y || y > confirm.y + confirm.height);
  const cancelled = page.waitForResponse(response => response.url() === origin + "/action");
  await page.getByRole("button", { name: "取消" }).click();
  await cancelled;
  assert.deepEqual(calls, [["prepare-resume"], ["cancel-resume", confirmation]]);
  calls.length = 0;
  await page.getByRole("button", { name: "交給 Agent" }).click();
  await page.getByRole("button", { name: "確認恢復" }).click();
  await page.locator("#finish").waitFor({ state: "hidden" });
  assert.deepEqual(calls, [["prepare-resume"], ["resume", confirmation]]);
  assert.equal(video, undefined);
  calls.length = 0;
  await page.reload();
  await page.getByRole("button", { name: "顯示手機畫面" }).click();
  await page.locator("#cover").waitFor({ state: "hidden" });
  assert.equal(await page.locator("#phone").evaluate(
    el => el.getContext("2d").getImageData(0, 0, 1, 1).data[0]), 91);
  for (const [width, height] of [[390,844],[1280,800]]) {
    await page.setViewportSize({ width, height });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  }
  await page.locator("#phone").click();
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("已連接"));
  assert.equal(calls[1][0], "tap");
  const [cx, cy] = physical ? [600, 1335] : [360, 640];
  assert.ok(Math.abs(calls[1][1] - cx) < 6 && Math.abs(calls[1][2] - cy) < 6);
  if (physical) {
    assert.equal(await page.locator("#install").count(), 0);
    assert.equal(calls[1][3], "0123456789abcdef");
  } else {
    await page.locator("#install").click();
    await page.getByRole("button", { name: "檢查 yuu 安裝狀態" }).click();
    await page.locator("#package").waitFor({ state: "hidden" });
  }
  await page.locator('[data-action="yuu"]').click();
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("尚未確認 yuu 在前景"));
  assert.deepEqual(calls.slice(2), physical ? [["yuu"]] : [["yuu-apk"], ["yuu-status"], ["yuu"]]);
  const beforeRetry = calls.length;
  await page.setViewportSize({ width: 360, height: 640 });
  video.end();
  await page.locator("#retry").waitFor();
  assert.ok(await page.locator("#resume").isVisible());
  assert.match(await page.locator("#reason").textContent(), /中斷/);
  assert.equal(await page.locator("#phone").evaluate(
    el => el.getContext("2d").getImageData(0, 0, 1, 1).data[0]), 0);
  const phone = await page.locator("#phone").boundingBox();
  const button = await page.locator("#retry").boundingBox();
  assert.ok(button.x >= phone.x && button.x + button.width <= phone.x + phone.width);
  assert.ok(button.y >= phone.y && button.y + button.height <= phone.y + phone.height);
  await page.locator("#retry").click();
  await page.getByText(/正在等候重連/).waitFor();
  await page.locator("#cover").waitFor({ state: "hidden" });
  assert.deepEqual(calls.slice(beforeRetry), [["ready"], ["ready"], ["connect"]]);
  await page.locator("#resume").click();
  await page.locator("#warning").waitFor();
  assert.equal(calls.at(-1)[0], "prepare-resume");
  await page.locator("#allow").click();
  await page.locator("#finish").waitFor({ state: "hidden" });
  assert.deepEqual(calls.at(-1), ["resume", confirmation]);
  assert.deepEqual(rejected, []);
});
}
