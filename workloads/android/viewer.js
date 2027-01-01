"use strict";

// Keep the device stream in this tab only. Never copy input to the clipboard,
// URL, browser storage, console or a second window.
const byId = (id) => document.getElementById(id);
const canvas = byId("phone");
const backend = document.body?.dataset?.backend ?? "emulator";
const physical = backend === "seeker";
const packages = !physical;
function positiveInt(value, fallback) {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : fallback;
}
const touchWidth = positiveInt(canvas.dataset?.touchWidth, physical ? 1200 : 720);
const touchHeight = positiveInt(canvas.dataset?.touchHeight, physical ? 2670 : 1280);
const installButton = packages ? byId("install") : null;
const packagePanel = packages ? byId("package") : null;
const cover = byId("cover");
const reason = byId("reason");
const retry = byId("retry");
const notice = byId("status");
const screenPanel = byId("screen");
const start = byId("start");
const resume = byId("resume");
const allow = byId("allow");
const denied = "請關閉其他手機分頁後重新整理。如已逾時，請在 T3 終端重新執行登入指令。";
const unavailable = "暫時未能連接手機。請稍後再試。";
const tab = crypto.randomUUID().replaceAll("-", "");
let context;
let frame;
let stream;
let touch;
let paintedView;
let activeAction = "";
let deviceDeadline = 0;
let finished = false;
let installGeneration = 0;
let checkOnly = false;
let confirmation;
let consentTimeout;
let enableConsent;
let confirmPointer = false;
let displayStarted = false;

function conceal(message, videoEnded = false) {
  touch = undefined;
  paintedView = undefined;
  stream?.abort();
  stream = undefined;
  frame?.data.fill(0);
  // A normal end of Android's 120s capture does not end this visible,
  // authenticated tab. Hiding, exiting or losing the connection does.
  if (!videoEnded) {
    installGeneration++;
    if (installButton) installButton.disabled = false;
  }
  context?.clearRect(0, 0, canvas.width, canvas.height);
  reason.textContent = message;
  cover.hidden = false;
  byId("controls").hidden = true;
  clearTimeout(consentTimeout);
  clearTimeout(enableConsent);
  allow.disabled = true;
  confirmPointer = false;
  confirmation = undefined;
  byId("confirm").hidden = true;
  // Only the server can decide whether the session still permits handoff.
  resume.hidden = finished;
  retry.hidden = finished;
  retry.disabled = Boolean(activeAction);
  // An old tab may still own the capture. Only a deliberate page reload
  // can claim a new tab after it releases the stream.
  retry.textContent = message === denied ? "重新整理頁面" : "重新連接畫面";
  retry.onclick = message === denied ? () => window.location.reload() : () => connect(true);
}

function landing(message) {
  conceal("");
  screenPanel.hidden = true;
  start.hidden = finished;
  notice.textContent = message;
}

async function cancelHandoff(token) {
  const generation = installGeneration;
  activeAction = "cancel-resume";
  start.disabled = resume.disabled = true;
  try {
    const response = await request("/action", ["cancel-resume", token], AbortSignal.timeout(6000));
    if (response.ok && (await response.json()).cancelled === true) return;
  } catch {
    // On unload the browser may lose the response. The offer still expires.
  } finally {
    if (activeAction === "cancel-resume") activeAction = "";
    start.disabled = resume.disabled = false;
  }
  if (!finished && generation === installGeneration && !document.hidden) {
    notice.textContent = "未能確認取消。原有確認要求會在 1 分鐘內失效，請勿在其他分頁確認。";
  }
}

function dismissHandoff() {
  const token = confirmation;
  landing("已取消交接，Agent 仍然暫停。");
  if (token) return cancelHandoff(token);
}

async function prepareHandoff() {
  if (activeAction || finished || confirmation || document.hidden) return;
  landing("正在核對私人連線…");
  activeAction = "prepare-resume";
  start.disabled = resume.disabled = true;
  const generation = installGeneration;
  try {
    const response = await request("/action", ["prepare-resume"], AbortSignal.timeout(12000));
    const result = response.ok ? await response.json() : null;
    const valid = typeof result?.confirmation === "string" &&
      /^[A-Za-z0-9_-]{32}$/.test(result.confirmation);
    if (finished) return;
    if (generation !== installGeneration || document.hidden) {
      if (valid) await cancelHandoff(result.confirmation);
      return;
    }
    if (!valid) {
      notice.textContent = connectionIssue(response.status);
      return;
    }
    byId("badge").textContent = "Agent 已暫停";
    confirmation = result.confirmation;
    start.hidden = resume.hidden = true;
    byId("confirm").hidden = false;
    notice.textContent = "手機畫面已關閉，Agent 仍然暫停。";
    // A double tap on the previous screen is not consent. Only arm the
    // current visible offer after the warning has been presented.
    enableConsent = setTimeout(() => {
      if (!finished && !document.hidden && generation === installGeneration &&
          confirmation === result.confirmation) allow.disabled = false;
    }, 1000);
    consentTimeout = setTimeout(() => landing("確認已逾時，Agent 仍然暫停。"), 60000);
  } catch {
    if (!finished && generation === installGeneration) notice.textContent = unavailable;
  } finally {
    if (activeAction === "prepare-resume") activeAction = "";
    start.disabled = resume.disabled = false;
  }
}

function request(path, args, signal) {
  return fetch(path, {
    method: "POST",
    mode: "same-origin",
    referrerPolicy: "same-origin",
    redirect: "error",
    credentials: "same-origin",
    cache: "no-store",
    keepalive: args[0] === "cancel-resume",
    headers: { "Content-Type": "application/json", "X-Android-Operator": "1", "X-Android-Tab": tab },
    body: JSON.stringify(args),
    signal,
  });
}

function offerPackageCheck() {
  if (!packages || !installButton) return;
  checkOnly = true;
  installButton.textContent = "檢查 yuu 安裝狀態";
}

function connectionIssue(status) {
  return status === 401 || status === 403 ? denied : unavailable;
}

async function action(...args) {
  if (!packages && (args[0] === "yuu-apk" || args[0] === "yuu-status")) return false;
  if (physical && ["tap", "swipe", "back"].includes(args[0])) {
    if (!paintedView) return false;
    args.push(paintedView);
  }
  const closing = args[0] === "close";
  const resuming = args[0] === "resume";
  // A confirmed handover and close are mutually exclusive decisions.
  if (finished || (activeAction && (!closing || activeAction === "resume"))) return false;
  if (resuming && (!confirmation || args[1] !== confirmation || document.hidden)) return false;
  if (confirmation && !resuming && !closing) return false;
  activeAction = args[0];
  byId("close").disabled = resuming;
  if (resuming) {
    landing("正在核對 Android 主畫面…");
    start.hidden = resume.hidden = true;
  }
  if (closing) {
    // Terminate locally even if the device lock is busy or the network
    // has gone away. Only a confirmed close can report the server state.
    finished = true;
    conceal("畫面已關閉，正在結束私人操作…");
    byId("finish").hidden = true;
    byId("badge").textContent = "正在確認狀態";
    notice.textContent = "本頁已停止串流。";
  }
  retry.disabled = true;
  const generation = installGeneration;
  const packageAction = packages && (args[0] === "yuu-apk" || args[0] === "yuu-status");
  let checkScheduled = false;
  try {
    if (packageAction) {
      if (installButton) installButton.disabled = true;
      notice.textContent = checkOnly ? "正在檢查安裝狀態。" : "正在下載和驗證 yuu，請保持此頁開啟。";
    }
    // Two package checks (20s each) and one install (45s) can share a request.
    const timeout = ["yuu-apk", "yuu"].includes(args[0]) ? 100000 : 55000;
    if (packageAction || args[0] === "yuu") {
      deviceDeadline = performance.now() + timeout;
    }
    const response = await request("/action", args, AbortSignal.timeout(timeout));
    const result = response.ok ? await response.json() : null;
    if (finished && !closing) return false;
    if (closing && result?.private !== true) throw new Error("Unconfirmed close");
    if (resuming && [403, 502, 503, 504].includes(response.status)) {
      byId("badge").textContent = "交接狀態未確認";
      landing("未能確認交接。請先核對 T3 的狀態。如 Agent 仍暫停，待手機開機後可重新選擇「交給 Agent」。");
      return false;
    }
    if (resuming && result?.private !== false) throw new Error("Unconfirmed handoff");
    if (!response.ok) {
      if (packageAction) offerPackageCheck();
      notice.textContent = packageAction
        ? "無法確認安裝，請稍後檢查安裝狀態。"
        : args[0] === "yuu"
        ? "未能確認 yuu 是否已開啟，請檢查手機畫面。"
        : "操作未獲確認。請先核對畫面，如已逾時請在 T3 重新執行登入指令。";
      return false;
    }
    if ("private" in result) {
      finished = true;
      conceal("私人操作已結束");
      byId("finish").hidden = true;
      byId("badge").textContent = result.private ? "Agent 已暫停" : "Agent 已恢復";
      notice.textContent = result.private
        ? "已停止串流。要再次操作，請在 T3 終端重新執行登入指令。"
        : "手機已返回主畫面，可以關閉此頁。";
    } else if (packageAction) {
      if (result.pending === true || result.yuu === false) {
        offerPackageCheck();
        notice.textContent = "Android 尚未確認安裝，可能仍在處理。請稍後按「檢查 yuu 安裝狀態」。";
        return false;
      }
      if (args[0] === "yuu-apk" && result.downloading === true) {
        // Only a confirmed download in progress can schedule the next
        // request. Never retry a lost installation response or a hidden tab.
        const check = () => {
          if (finished || generation !== installGeneration || document.hidden) return;
          // A manual reconnect must have time to check readiness and wake
          // the phone without a scheduled package action taking its place.
          if (activeAction || (stream && !cover.hidden)) setTimeout(check, 500);
          else void action("yuu-apk");
        };
        if (generation === installGeneration && !document.hidden) {
          checkScheduled = true;
          setTimeout(check, 2000);
        }
        return true;
      }
      if (result.yuu !== true) throw new Error("Missing package confirmation");
      if (packagePanel) packagePanel.hidden = true;
      notice.textContent = "yuu 已安裝，可以按「開啟 yuu」。";
    } else if (args[0] === "yuu" && result.ok !== true) {
      notice.textContent = "Android 已收到開啟要求，尚未確認 yuu 在前景。請檢查手機畫面。";
      return false;
    } else {
      notice.textContent = "已連接。請在手機畫面上直接操作。";
    }
    return true;
  } catch {
    // The operation may have reached Android. Never replay a tap or handoff.
    if (resuming) {
      finished = true;
      byId("finish").hidden = true;
      byId("badge").textContent = "狀態未確認";
      notice.textContent = "未收到交接結果，請勿重複提交。要確保 Agent 暫停，請在 T3 終端執行 bash scripts/android-session.sh pause。";
      return false;
    }
    if (closing) {
      reason.textContent = "畫面已關閉，未能確認伺服器已結束私人操作。";
      byId("badge").textContent = "狀態未確認";
      notice.textContent = "請關閉此分頁。如需暫停 Agent，請在 T3 終端執行 bash scripts/android-session.sh pause。";
      return false;
    }
    if (finished) return false;
    if (packageAction) offerPackageCheck();
    notice.textContent = "未收到確認，請勿重複提交。請核對手機畫面和 T3 的狀態。";
    return false;
  } finally {
    if (activeAction === args[0]) {
      activeAction = "";
      byId("close").disabled = false;
      retry.disabled = false;
      deviceDeadline = 0;
    }
    if (packageAction && !checkScheduled && generation === installGeneration && installButton) {
      installButton.disabled = false;
    }
  }
}

function unpack(encoded) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(encoded);
  const raw = atob(encoded);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

async function decode(encoded) {
  const packed = unpack(encoded);
  const decoded = new Blob([packed]).stream().pipeThrough(new DecompressionStream("deflate"));
  const rgb = new Uint8Array(await new Response(decoded).arrayBuffer());
  if (rgb.length !== canvas.width * canvas.height * 3) throw new Error("Frame size");
  return rgb;
}

function draw(rgb) {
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

// Drain the network while decoding. Keep at most one waiting frame, so a
// slow browser catches up immediately instead of replaying old screens.
function latestFrame(channel) {
  let pending;
  let decoding = false;
  let generation = 0;
  channel.signal.addEventListener("abort", () => { pending = undefined; }, { once: true });
  return async (encoded) => {
    if (channel !== stream || channel.signal.aborted) return;
    if (physical && encoded === null) {
      generation++;
      pending = touch = paintedView = undefined;
      frame?.data.fill(0);
      context?.clearRect(0, 0, canvas.width, canvas.height);
      return;
    }
    pending = encoded;
    if (decoding) return;
    decoding = true;
    try {
      let skipped = false;
      while (pending && channel === stream && !channel.signal.aborted) {
        const current = pending;
        pending = undefined;
        const before = generation;
        if (physical && !/^[0-9a-f]{16},/.test(current)) throw new Error("Missing view reference");
        const view = physical ? current.slice(0, 16) : undefined;
        const rgb = await decode(physical ? current.slice(17) : current);
        if (channel !== stream || channel.signal.aborted || document.hidden || finished) return;
        if (before !== generation) continue;
        // A newer frame arrived during decompression. Skip its predecessor's
        // pixel copy and paint, but never starve a consistently slow browser.
        skipped = Boolean(pending) && !skipped;
        if (!skipped) {
          if (physical && paintedView !== view) touch = undefined;
          draw(rgb);
          paintedView = view;
        }
      }
    } catch {
      channel.abort();
    } finally {
      decoding = false;
    }
  };
}

// Only an explicit retry can wait. Poll a read-only boot check, never the
// wake action, a gesture, or a request whose outcome is unknown.
async function waitForPhone(channel) {
  const deadline = setTimeout(() => channel.abort(), 120000);
  try {
    while (!channel.signal.aborted && !document.hidden) {
      try {
        const response = await request("/action", ["ready"], channel.signal);
        if (response.ok) {
          const result = await response.json();
          if (result?.ready === true) return;
          if (result?.ready !== false) return unavailable;
        } else if (![502, 503, 504].includes(response.status)) {
          return connectionIssue(response.status);
        }
      } catch (error) {
        // Fetch reports a dropped connection as TypeError. Only this
        // read-only probe can be repeated after a transport failure.
        if (error?.name !== "TypeError") return unavailable;
      }
      if (channel.signal.aborted || document.hidden) break;
      reason.textContent = "手機暫時離線，正在等候重連，最多 2 分鐘。";
      await new Promise(resolve => {
        function done() {
          clearTimeout(timer);
          channel.signal.removeEventListener("abort", done);
          resolve();
        }
        const timer = setTimeout(done, 4000);
        channel.signal.addEventListener("abort", done, { once: true });
      });
    }
    return unavailable;
  } finally {
    clearTimeout(deadline);
  }
}

async function connect(reconnecting = false) {
  if (finished || activeAction || confirmation || stream || document.hidden) return;
  displayStarted = true;
  start.hidden = true;
  screenPanel.hidden = false;
  const channel = new AbortController();
  stream = channel;
  retry.hidden = true;
  reason.textContent = "正在連接手機…";
  let message = unavailable;
  let watchdog;
  let expired = false;
  let videoEnded = false;
  const checkStream = () => {
    // Installation and launch hold the device lock that also guards
    // heartbeats. Give only the current request its bounded reply window.
    const remaining = deviceDeadline - performance.now();
    if (remaining > 0 && stream === channel && !document.hidden) {
      watchdog = setTimeout(checkStream, Math.min(15000, remaining));
    } else {
      channel.abort();
    }
  };
  const heartbeat = () => {
    clearTimeout(watchdog);
    watchdog = setTimeout(checkStream, 15000);
  };
  try {
    // The operator can hand off from a browser with no working canvas.
    context ??= canvas.getContext("2d", { alpha: false });
    if (!context) {
      message = "瀏覽器無法顯示手機畫面。仍可直接交給 Agent。";
      return;
    }
    frame ??= context.createImageData(canvas.width, canvas.height);
    if (!("DecompressionStream" in window)) {
      message = "請使用支援串流解壓縮的新版瀏覽器。";
      return;
    }
    if (reconnecting) {
      const error = await waitForPhone(channel);
      if (error || channel.signal.aborted || channel !== stream || document.hidden) {
        message = error || unavailable;
        return;
      }
      reason.textContent = "正在連接手機…";
    }
    // Keep the one-shot wake on the stream's abort signal, outside the
    // action queue. Closing must work while the wake reply is in flight.
    watchdog = setTimeout(() => channel.abort(), 55000);
    const wake = await request("/action", ["connect"], channel.signal);
    if (!wake.ok) {
      message = connectionIssue(wake.status);
      return;
    }
    const { yuu } = await wake.json();
    if (channel.signal.aborted || channel !== stream || document.hidden || finished) return;
    if (typeof yuu !== "boolean") return;
    if (packagePanel) packagePanel.hidden = packages ? yuu : true;
    notice.textContent = yuu
      ? "已偵測到 yuu。可開啟 App 或返回主畫面。"
      : !packages
      ? "未偵測到 yuu。可使用 yuu 商店頁。"
      : checkOnly
      ? "Android 尚未確認安裝。請稍後按「檢查 yuu 安裝狀態」。"
      : "直接安裝使用 Aptoide 的發行商簽署版本，毋須登入 Google。";
    heartbeat();
    const response = await request("/video", [], channel.signal);
    if (!response.ok || response.headers.get("Content-Type") !== "text/event-stream") {
      message = connectionIssue(response.status);
      return;
    }
    message = "畫面連線中斷。重新連接後，請先核對手機上的操作結果。";
    const render = latestFrame(channel);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (stream === channel) {
      const { value, done } = await reader.read();
      if (done) {
        videoEnded = expired && !buffer && !channel.signal.aborted;
        break;
      }
      heartbeat();
      buffer += value;
      let end;
      let newest;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        if (end > 3000000) throw new Error("Stream limit");
        const event = buffer.slice(0, end);
        buffer = buffer.slice(end + 2);
        expired = event === ": capture-expired";
        if (physical && event === ": view changed") {
          newest = undefined;
          void render(null);
        }
        if (event.startsWith("data:")) newest = event.slice(5);
      }
      if (buffer.length > 3000000) throw new Error("Stream limit");
      // One network read can contain a whole burst of obsolete screens.
      if (newest) void render(newest);
    }
  } catch {
    // Keep the stage-specific message. Never display server or device data.
    videoEnded = false;
  } finally {
    clearTimeout(watchdog);
    if (channel === stream) {
      if (!videoEnded) notice.textContent = "如連線已逾時，請在 T3 終端執行 bash scripts/android-session.sh login。";
      else if (!installButton?.disabled) notice.textContent = "請在這個分頁重新連接畫面。";
      conceal(videoEnded ? "本次畫面串流已滿 2 分鐘。" : message, videoEnded);
    }
  }
}

function point(event) {
  const box = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - box.left) * touchWidth / box.width);
  const y = Math.floor((event.clientY - box.top) * touchHeight / box.height);
  return [
    Math.max(0, Math.min(touchWidth - 1, x)),
    Math.max(0, Math.min(touchHeight - 1, y)),
  ];
}

canvas.addEventListener("pointerdown", (event) => {
  if (!event.isPrimary || event.button !== 0 || activeAction || !cover.hidden || (physical && !paintedView)) return;
  canvas.setPointerCapture(event.pointerId);
  touch = { id: event.pointerId, start: point(event), time: performance.now() };
});
canvas.addEventListener("pointercancel", () => { touch = undefined; });
canvas.addEventListener("pointerup", (event) => {
  if (event.pointerId !== touch?.id || !cover.hidden || activeAction) return;
  const { start, time } = touch;
  touch = undefined;
  const end = point(event);
  const duration = Math.round(performance.now() - time);
  const distance = Math.hypot(start[0] - end[0], start[1] - end[1]);
  if (distance < 12 && duration < 500) {
    void action("tap", ...start);
  } else {
    // Android starts the gesture on pointerup. Shorten quick flicks without
    // changing deliberate slow drags or long presses.
    const replay = distance >= 100 && duration < 450 ? Math.round(duration * 0.55) : duration;
    void action("swipe", ...start, ...end, Math.min(3000, Math.max(80, replay)));
  }
});
canvas.addEventListener("contextmenu", (event) => event.preventDefault());
for (const button of document.querySelectorAll("[data-action]")) {
  button.onclick = () => action(button.dataset.action);
}
byId("close").onclick = () => action("close");
if (installButton) installButton.onclick = () => action(checkOnly ? "yuu-status" : "yuu-apk");
// After cancelling a handoff, the previous capture may still be draining.
start.onclick = () => connect(displayStarted);
resume.onclick = prepareHandoff;
byId("cancel").onclick = dismissHandoff;
allow.onpointerdown = (event) => {
  confirmPointer = !allow.disabled && event.isPrimary && event.button === 0;
};
allow.onpointercancel = () => { confirmPointer = false; };
allow.onclick = (event) => {
  const pressed = confirmPointer;
  confirmPointer = false;
  // Keyboard and assistive activation have a click count of zero.
  if (allow.disabled || (event?.detail && (!pressed || event.detail !== 1))) return;
  return action("resume", confirmation);
};
function hidePhone() {
  if (finished || activeAction === "resume") return;
  if (confirmation) void dismissHandoff();
  else if (screenPanel.hidden) landing("私人畫面已關閉。如需交接，請再次選擇「交給 Agent」。");
  else conceal(reason.textContent === denied ? denied : "畫面已隱藏");
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hidePhone();
});
window.addEventListener("pagehide", hidePhone);
