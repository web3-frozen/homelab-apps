"use strict";

// Keep the device stream in this tab only. Never copy input to the clipboard,
// URL, browser storage, console or a second window.
const byId = (id) => document.getElementById(id);
const canvas = byId("phone");
const context = canvas.getContext("2d", { alpha: false });
const cover = byId("cover");
const notice = byId("status");
const tab = crypto.randomUUID().replaceAll("-", "");
let stream;
let touch;
let busy = false;
let finished = false;

function conceal(message) {
  touch = undefined;
  stream?.abort();
  stream = undefined;
  context.clearRect(0, 0, canvas.width, canvas.height);
  cover.textContent = message;
  cover.hidden = false;
  byId("controls").hidden = true;
  byId("confirm").hidden = true;
  byId("resume").hidden = true;
  byId("retry").hidden = finished;
}

function request(path, args, signal) {
  return fetch(path, {
    method: "POST",
    mode: "same-origin",
    referrerPolicy: "same-origin",
    redirect: "error",
    credentials: "same-origin",
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Android-Operator": "1", "X-Android-Tab": tab },
    body: JSON.stringify(args),
    signal,
  });
}

async function action(...args) {
  if (busy || finished) return false;
  busy = true;
  try {
    const response = await request("/action", args, AbortSignal.timeout(55000));
    if (!response.ok) {
      notice.textContent = args[0] === "yuu"
        ? "未能開啟 yuu，請先在 Play 商店確認安裝完成。"
        : "操作未獲確認。請先核對畫面，如已逾時請在 T3 重新執行登入指令。";
      return false;
    }
    const result = await response.json();
    if ("private" in result) {
      finished = true;
      conceal("私人操作已結束");
      byId("finish").hidden = true;
      byId("badge").textContent = result.private ? "Agent 已暫停" : "Agent 已恢復";
      notice.textContent = result.private
        ? "已停止串流。要再次操作，請在 T3 終端重新執行登入指令。"
        : "手機已返回主畫面，可以關閉此頁。";
    } else if (args[0] === "connect") {
      notice.textContent = result.yuu
        ? "已偵測到 yuu。可開啟 App 或返回主畫面。"
        : "按「yuu 商店頁」即可在手機開啟官方下載頁。";
    } else {
      notice.textContent = "已連接。請在手機畫面上直接操作。";
    }
    return true;
  } catch {
    // The operation may have reached Android. Never replay a tap or handoff.
    notice.textContent = "未收到確認，請勿重複提交。請核對手機畫面和 T3 的狀態。";
    return false;
  } finally {
    busy = false;
  }
}

async function draw(encoded, channel) {
  const packed = Uint8Array.from(atob(encoded), (ch) => ch.charCodeAt(0));
  const decoded = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate"));
  const rgb = new Uint8Array(await new Response(decoded).arrayBuffer());
  if (rgb.length !== canvas.width * canvas.height * 3) throw new Error("Frame size");
  if (channel !== stream || document.hidden || finished) return;
  const frame = context.createImageData(canvas.width, canvas.height);
  for (let i = 0, j = 0; i < rgb.length; i += 3, j += 4) {
    frame.data[j] = rgb[i];
    frame.data[j + 1] = rgb[i + 1];
    frame.data[j + 2] = rgb[i + 2];
    frame.data[j + 3] = 255;
  }
  context.putImageData(frame, 0, 0);
  cover.hidden = true;
  byId("controls").hidden = false;
  byId("resume").hidden = !byId("confirm").hidden;
}

async function connect() {
  if (finished || busy || stream || document.hidden) return;
  const channel = new AbortController();
  stream = channel;
  byId("retry").hidden = true;
  cover.textContent = "正在連接手機…";
  let watchdog;
  const heartbeat = () => {
    clearTimeout(watchdog);
    watchdog = setTimeout(() => channel.abort(), 15000);
  };
  try {
    if (!("DecompressionStream" in window)) {
      notice.textContent = "請使用支援串流解壓縮的新版瀏覽器。";
      return;
    }
    if (!await action("connect") || channel !== stream) return;
    heartbeat();
    const response = await request("/video", [], channel.signal);
    if (!response.ok || response.headers.get("Content-Type") !== "text/event-stream") {
      notice.textContent = "同時只能使用一個分頁。請關閉其他分頁，或在 T3 重新執行登入指令。";
      return;
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (stream === channel) {
      const { value, done } = await reader.read();
      if (done) break;
      heartbeat();
      buffer += value;
      if (buffer.length > 3000000) throw new Error("Stream limit");
      let end;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        const event = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        if (event.startsWith("data:")) await draw(event.slice(5), channel);
      }
    }
  } catch {
    if (channel === stream) notice.textContent = "串流中斷。請重新連接畫面或在 T3 重新執行登入指令。";
  } finally {
    clearTimeout(watchdog);
    if (channel === stream) conceal("畫面連線已結束");
  }
}

function point(event) {
  const box = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - box.left) * 720 / box.width);
  const y = Math.floor((event.clientY - box.top) * 1280 / box.height);
  return [Math.max(0, Math.min(719, x)), Math.max(0, Math.min(1279, y))];
}

canvas.addEventListener("pointerdown", (event) => {
  if (!event.isPrimary || event.button !== 0 || busy || !cover.hidden) return;
  canvas.setPointerCapture(event.pointerId);
  touch = { id: event.pointerId, start: point(event), time: performance.now() };
});
canvas.addEventListener("pointercancel", () => { touch = undefined; });
canvas.addEventListener("pointerup", (event) => {
  if (event.pointerId !== touch?.id || !cover.hidden || busy) return;
  const { start, time } = touch;
  touch = undefined;
  const end = point(event);
  const duration = Math.round(performance.now() - time);
  if (Math.hypot(start[0] - end[0], start[1] - end[1]) < 12 && duration < 500) {
    void action("tap", ...start);
  } else {
    void action("swipe", ...start, ...end, Math.min(3000, Math.max(100, duration)));
  }
});
canvas.addEventListener("contextmenu", (event) => event.preventDefault());
for (const button of document.querySelectorAll("[data-action]")) {
  button.onclick = () => action(button.dataset.action);
}
byId("close").onclick = () => action("close");
byId("resume").onclick = () => {
  byId("resume").hidden = true;
  byId("confirm").hidden = false;
};
byId("cancel").onclick = () => {
  byId("confirm").hidden = true;
  byId("resume").hidden = false;
};
byId("allow").onclick = () => action("resume");
byId("retry").onclick = connect;
function hidePhone() {
  if (!finished) conceal("畫面已隱藏");
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hidePhone();
});
window.addEventListener("pagehide", hidePhone);
void connect();
