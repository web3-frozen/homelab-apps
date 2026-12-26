import { mountGenso } from "./genso.js";
const $ = (id) => document.getElementById(id);
const hk = "https://www.8591.com.hk/mall/";
const tw = "https://www.8591.com.tw/v3/mall/";
const games = {
  kirinHK: ["巨商", "麒麟服 · 香港站", "億金", hk + "list/12?s=96&t=1", "麒"],
  kirin: [
    "巨商",
    "麒麟服 · 台灣站",
    "億金",
    tw + "list/346?searchType=0",
    "麒",
  ],
  tgm: ["巨商", "國際服待核實 · 香港站", "億巨幣", hk + "list/12?s=94", "巨"],
  poe: ["流亡黯道 2", "國際服 · 香港站", "神聖石", hk + "list/14665?t=1", "P"],
  artale: [
    "Artale",
    "繁中服 · 台灣站",
    "億楓幣",
    tw + "list/61990?searchServer=64071&searchType=0",
    "A",
  ],
  ro: [
    "RO 仙境傳說",
    "查爾斯 · 台灣站",
    "億 R 幣",
    tw + "list/22?action=list&id=22&module=mallList&searchType=0",
    "R",
  ],
  msu: [
    "MapleStory N",
    "MSU · 台灣站",
    "份 10 萬 NESO",
    tw + "list/64261?searchType=0",
    "M",
  ],
  yanyun: ["燕雲十六聲", "台灣站", "", tw + "list/59545", "燕"],
};
const state = {
  ok: "已讀取",
  partial: "部分資料",
  blocked: "存取受限",
  failed: "未能讀取",
};
const view = new URLSearchParams(location.search).get("view");
const full = view === "all", genso = view === "genso";
const visibleKeys = Object.keys(games).filter((k) =>
  full || games[k][3].startsWith(hk)
);
const requested = location.hash.slice(1);
let data, active = visibleKeys.includes(requested) ? requested : "kirinHK";
if (genso) {
  $("hkdView").removeAttribute("aria-current");
  $("gensoView").setAttribute("aria-current", "page");
  $("heading").textContent = "元素騎士成交";
  $("region").textContent = "Polygon";
  $("currency").textContent = "USDT / HKD";
  $("subtitle").textContent =
    "每小時更新已成交的道具。選擇素材，試算扣除寄放與市場費後的價值。";
} else if (full) {
  $("hkdView").removeAttribute("aria-current");
  $("allView").setAttribute("aria-current", "page");
  $("heading").textContent = "遊戲市場行情";
  $("region").textContent = "8591 台灣・香港";
  $("subtitle").textContent =
    "每小時採集公開放盤與已售數字，所有金額以港幣顯示。";
  for (const id of ["bank", "estimate", "conversions"]) $(id).hidden = false;
} else {
  $("footnote").textContent =
    "只列香港站以港幣標價的放盤。中位數只計本輪符合區服、數量和刊登時間條件的樣本，不能代表成交價。";
}
let local = false, busy = false;
const fmt = (n, d = 2) =>
  n.toLocaleString("zh-HK", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
const cash = (n) => n === null ? "—" : "HK$" + fmt(n, n > 0 && n < 0.1 ? 4 : 2);
const when = (stamp) =>
  stamp
    ? new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Hong_Kong",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(stamp).replace(",", "")
    : "—";
const clock = (stamp) => when(stamp).slice(-5);
function el(tag, txt, cls) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (txt !== undefined) node.textContent = txt;
  return node;
}
function group(cls, ...items) {
  const n = el("div", undefined, cls);
  n.append(...items);
  return n;
}
function link(url, txt) {
  const n = el("a", txt);
  n.href = url;
  n.target = "_blank";
  n.rel = "noopener noreferrer";
  return n;
}
function median(list) {
  if (!list.length) return null;
  const n = [...list].sort((a, b) => a - b), mid = n.length >> 1;
  return (n[mid] + n[(n.length - 1) >> 1]) / 2;
}
function isRecent(q) {
  const age = q.age.match(/^(\d+)(秒|分鐘|小時|天|日|週)前$/);
  return age &&
    Number(age[1]) *
          ({
            秒: 1,
            分鐘: 60,
            小時: 3600,
            天: 86400,
            日: 86400,
            週: 604800,
          }[age[2]]) < 28 * 86400;
}
function sample(k) {
  const m = data.markets[k], hkPage = games[k][3].startsWith(hk);
  const current = m.rows.filter((q) =>
    q.at >= data.start && q.price !== null && q.bucket !== "unknown" &&
    (!hkPage || isRecent(q)) && (!local || q.origin === "hk")
  );
  let bucket = "";
  if (k === "poe") {
    const name = data.poe?.league?.toUpperCase();
    const labels = [...new Set(current.map((q) => q.bucket))].filter((b) =>
      b !== "UNSPECIFIED"
    );
    bucket = labels.find((b) => name && b === name + " LEAGUE") ||
      labels.find((b) =>
        b === "CONQUERORS LEAGUE" && name === "CONQUERORS OF WRAECLAST"
      ) ||
      labels.sort((a, b) =>
        current.filter((q) => q.bucket === b).length -
        current.filter((q) => q.bucket === a).length
      )[0] || "";
  }
  const rows = k === "poe"
    ? current.filter((q) => q.bucket === bucket)
    : current;
  return { rows, mid: median(rows.map((q) => q.price)), bucket };
}
function tile(title, value, sub) {
  return group(
    "metric",
    el("span", title),
    el("strong", value),
    el("span", sub),
  );
}
function totals() {
  if (!full) {
    const recent = visibleKeys.flatMap((k) => sample(k).rows);
    const domestic = recent.filter((q) => q.origin === "hk").length;
    const crossListed = recent.filter((q) => q.origin === "tw").length;
    const n = sample("kirinHK");
    $("metrics").replaceChildren(
      tile("近期可比放盤", recent.length + " 張", "已按遊戲及區服篩選"),
      tile(
        "麒麟服每億金",
        cash(n.mid),
        n.rows.length ? n.rows.length + " 張近期叫價中位數" : "暫無可比叫價",
      ),
      tile("香港本土標記", domestic + " 張", "只計明示本土的可比盤"),
      tile(
        "台灣代售",
        crossListed + " 張",
        local
          ? "已篩走非本土商品"
          : "另有 " + (recent.length - domestic - crossListed) +
            " 張來源待核實",
      ),
    );
    return;
  }
  const all = Object.values(data.markets);
  const rows = all.flatMap((m) => m.rows).filter((q) => q.at >= data.start);
  const total =
    all.filter((m) => m.status === "ok" || m.status === "partial").length;
  const counters = rows.filter((q) => q.soldAt >= data.start).length;
  const matched = rows.filter((q) =>
    q.soldAt >= data.start && q.delta !== null
  );
  $("metrics").replaceChildren(
    tile("本輪讀到的市場", total + " / " + all.length, "包括部分資料及空列表"),
    tile(
      local ? "麒麟服本土標記叫價" : "麒麟服近期叫價",
      cash(sample("kirinHK").mid),
      "港站每億金 · 近四週中位數",
    ),
    tile("讀到累計已售", counters + " 張", "本輪有明確已售標籤的商品"),
    tile(
      "可比較的已售增量",
      matched.length
        ? "+" + fmt(matched.reduce((s, q) => s + q.delta, 0), 0)
        : "—",
      matched.length
        ? matched.length + " 張商品有前次讀數"
        : "等候下次有效讀數",
    ),
  );
}
function nav() {
  const out = [];
  for (const k of visibleKeys) {
    const [name, server, , , mark] = games[k];
    const n = el("button");
    n.type = "button";
    n.setAttribute("aria-pressed", k === active ? "true" : "false");
    const price = sample(k).mid;
    const val = price === null
      ? k === "msu" && data.rates.nxpc && !local
        ? "見幣價"
        : k === "tgm"
        ? "待核實"
        : "—"
      : cash(price);
    n.append(
      el("span", mark, "mark"),
      group("game", el("strong", name), el("span", server)),
      el("span", val, "number"),
    );
    n.addEventListener("click", () => {
      const scroll = $("tabs").scrollLeft;
      active = k;
      history.replaceState(null, "", "#" + k);
      render();
      $("tabs").scrollLeft = scroll;
      const chosen = $("tabs").querySelector('[aria-pressed="true"]');
      chosen.focus({ preventScroll: true });
      chosen.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    out.push(n);
  }
  $("tabs").replaceChildren(...out);
}
const notes = {
  kirinHK:
    "香港站可能包含台灣代售。只取標為麒麟、遊戲幣、明示億金數量，並於近四週刊登的叫價。舊盤保留供查閱。",
  kirin:
    "台站金額先按臺灣銀行中間價折算，僅供比價。和香港站分開計算，以免把同件代售商品重複計入。",
  tgm:
    "「國服」及「其他」不足以確認國際服。未核實區服的叫價獨立顯示，不計入中位數。",
  poe:
    "只看國際服神聖石。同一聯盟的近四週叫價才放在一起，中位數優先採用能核對的現行聯盟。",
  artale: "只接受繁中服楓幣。每次最多抽查三張商品的累計已售。",
  ro: "只接受查爾斯 R 幣。每次最多抽查三張商品的累計已售。",
  msu:
    "台站沒有可驗證放盤時，可參考下方 NXPC 報價。代幣報價不代表可經香港銀行提款。",
  yanyun:
    "排除帳號、代練、代儲及無法核對單位的商品。目前未核實可用於打寶收入的標準報價。",
};
function detail() {
  const k = active,
    [name, server, unit, url] = games[k],
    m = data.markets[k],
    { mid, rows, bucket } = sample(k);
  const badge = el(
    "span",
    state[m.status],
    m.status === "ok" ? "good" : "caution",
  );
  const header = group(
    "row",
    group("name", el("h2", name), el("span", server)),
    badge,
  );
  const source = group(
    "row meta",
    el(
      "span",
      (m.at ? "資料 " + when(m.at) : "本輪沒有可用資料") +
        (m.seen !== null ? " · 列表 " + m.seen + " 筆" : "") +
        (m.service ? " · 已排除服務或帳號 " + m.service + " 筆" : ""),
    ),
    link(url, "8591 原頁"),
  );
  const focus = group(
    "focus",
    el(
      "span",
      unit
        ? "每" + (k === "msu" ? " 10 萬 NESO" : " 1 " + unit) + " 參考中位數"
        : "可比叫價",
    ),
    el("strong", mid === null ? "暫無可比價" : cash(mid)),
    el(
      "span",
      rows.length
        ? (bucket ? bucket + " · " : "") + rows.length + " 張放盤" +
          (rows.length > 1
            ? " · " + cash(Math.min(...rows.map((q) => q.price))) + " 至 " +
              cash(Math.max(...rows.map((q) => q.price)))
            : "")
        : "未達取樣條件",
    ),
  );
  const filter = el(
    "button",
    local ? "顯示所有參考盤" : "只看明示香港本土商品",
    "filter",
  );
  filter.setAttribute("aria-pressed", String(local));
  filter.type = "button";
  filter.addEventListener("click", () => {
    local = !local;
    render();
    $("intro").querySelector("button").focus({ preventScroll: true });
  });
  $("intro").replaceChildren(
    header,
    source,
    focus,
    el("p", notes[k], "explain"),
    ...(url.startsWith(hk)
      ? [
        el(
          "p",
          (rows.length
            ? "納入參考價的放盤中，" +
              rows.filter((q) => q.origin === "tw").length + " 張屬台灣代售，" +
              rows.filter((q) => q.origin === "hk").length + " 張明示香港本土。"
            : "") +
            "香港站未核實到公開已售數字，叫價只供參考。",
          "availability",
        ),
      ]
      : []),
    group("row filterline", el("h3", "公開放盤"), filter),
  );
  const ranked = [...m.rows].filter((q) => !local || q.origin === "hk").sort((
    a,
    b,
  ) =>
    Number(rows.includes(b)) - Number(rows.includes(a)) || b.at - a.at ||
    (a.price ?? Infinity) - (b.price ?? Infinity)
  );
  const empty = local
    ? "這批沒有證據確認屬香港本土的商品，未核實及台灣商品均已隱藏。"
    : m.status === "failed" || m.status === "blocked"
    ? "未取得可驗證的列表。保留市場位置，下輪再檢查。"
    : "本輪沒有符合條件的公開放盤。";
  if (!ranked.length) {
    $("quotes").replaceChildren(el("p", empty, "empty"));
    return;
  }
  const table = el("table"), tr = el("tr");
  for (
    const t of full
      ? ["商品與來源", "放盤數量", "每單位 HK$", "累計已售", "上次至今"]
      : ["商品與來源", "放盤數量", "每單位 HK$", "整批 HK$"]
  ) tr.append(el("th", t));
  table.createTHead().append(tr);
  const body = table.createTBody();
  for (const q of ranked) {
    const row = el("tr");
    const src = el("td");
    const platform = url.startsWith(hk) ? hk + "detail/" : tw + "detail/";
    const origin = q.origin === "hk"
      ? "香港本土標記"
      : q.origin === "tw"
      ? (url.startsWith(hk) ? "台灣代售" : "台站換算")
      : "來源待核實";
    const label = q.bucket === "unknown" ? origin + " · 區服待核實" : origin;
    src.append(
      link(platform + q.id, "#" + q.id),
      el("small", label + (k === "poe" ? " · " + q.bucket : "")),
    );
    const qty = el(
      "td",
      q.qty.toLocaleString("zh-HK", { maximumFractionDigits: 6 }) + " " + unit,
    );
    qty.append(el("small", q.age ? "刊登 " + q.age : "觀察 " + when(q.at)));
    const price = el("td", cash(q.price).replace("HK$", ""));
    price.append(
      el(
        "small",
        rows.includes(q)
          ? "納入中位數"
          : q.at < data.start
          ? "上次快照"
          : "只供參考",
        rows.includes(q) ? "included" : "",
      ),
    );
    if (!full) {
      const lot = el("td", q.price === null ? "—" : fmt(q.price * q.qty));
      row.append(src, qty, price, lot);
      body.append(row);
      continue;
    }
    const sold = el("td", q.sold === null ? "—" : fmt(q.sold, 0));
    if (q.soldAt) sold.append(el("small", when(q.soldAt)));
    const delta = el(
      "td",
      q.delta === null || q.soldAt < data.start ? "—" : "+" + fmt(q.delta, 0),
    );
    if (q.from && q.soldAt >= data.start) {
      delta.append(el("small", clock(q.from) + "–" + clock(q.soldAt)));
    }
    row.append(src, qty, price, sold, delta);
    body.append(row);
  }
  const frame = group("frame", table);
  frame.tabIndex = 0;
  frame.setAttribute("aria-label", "放盤表格，可捲動查看更多");
  $("quotes").replaceChildren(
    frame,
    el("p", "— 表示未有可靠數字。刊登時間以採集當刻的頁面標記為準。", "note"),
  );
}
function rates() {
  const { twd, nxpc } = data.rates, p = data.poe;
  function item(name, url, value, x) {
    return group(
      "rate",
      link(url, name),
      el("strong", value),
      el("span", x ? (x.ok ? "報價 " : "沿用 ") + when(x.at) : "未能更新"),
    );
  }
  $("rates").replaceChildren(
    item(
      "臺灣銀行 · 即期中間價",
      "https://rate.bot.com.tw/xrt/all/day?Lang=zh-TW",
      twd ? "每新台幣折 HK$" + fmt(twd.hkd, 4) : "—",
      twd,
    ),
    item(
      "CoinGecko · NXPC",
      "https://www.coingecko.com/en/coins/nexpace/hkd",
      nxpc ? "每枚 HK$" + fmt(nxpc.hkd, 4) : "—",
      nxpc,
    ),
    item(
      "poe.ninja · " + (p?.league ?? "POE 2"),
      "https://poe.ninja/poe2/economy",
      p
        ? "1 神聖石 ≈ " + fmt(p.exalted, 1) + " 崇高石 / " + fmt(p.chaos, 1) +
          " 混沌石"
        : "—",
      p,
    ),
  );
}
function render() {
  $("data").hidden = false;
  $("last").textContent = "更新於 " + when(data.at) + " HKT";
  totals();
  nav();
  detail();
  if (full) rates();
}
const trades = genso
  ? mountGenso({ $, fmt, el, link, when, median, tile })
  : null;
let etag;
async function refresh() {
  if (busy) return;
  busy = true;
  $("refresh").disabled = true;
  try {
    const r = await fetch(genso ? "/api/genso" : "/api/market", {
      headers: etag ? { "If-None-Match": etag } : {},
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
    if (r.status !== 304 || !data || !etag) {
      if (!r.ok) throw new Error("unavailable");
      const current = await r.json();
      if (
        current.at !== data?.at || current.through !== data?.through ||
        (genso && current.rate?.at !== data?.rate?.at)
      ) {
        if (genso) {
          trades.draw(current);
          $("last").textContent = "成交截至 " + when(current.at) + " HKT";
          etag = r.headers.get("etag");
          data = current;
        } else {
          data = current;
          render();
        }
      }
    }
    $("next").textContent = "香港時間 · " + clock(Date.now()) +
      " 已檢查 · 每 30 秒同步";
    const stale = Date.now() - data.at > 90 * 60000;
    $("warning").hidden = !stale;
    $("warning").textContent = stale
      ? "超過 90 分鐘未取得新一輪資料。下方為舊快照，請先核實來源。"
      : "";
  } catch {
    $("warning").hidden = false;
    $("warning").textContent = (genso && !data
      ? "尚未取得完整的 Polygon 成交快照。"
      : "暫時無法同步行情，") + "頁面會在 30 秒後再試。";
    if (!data) {
      $("last").textContent = "等候市場快照";
    }
  } finally {
    busy = false;
    $("refresh").disabled = false;
    trades?.expireQuote();
  }
}
$("gross").addEventListener("input", () => {
  const n = $("gross").valueAsNumber;
  const valid = $("gross").validity.valid && Number.isFinite(n) && n > 0;
  const fee = Math.min(2000, n / 10);
  $("charge").textContent = valid ? cash(fee) : "—";
  $("result").textContent = valid ? cash(n - fee) : "—";
});
$("refresh").addEventListener("click", refresh);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
setInterval(() => {
  if (!document.hidden) refresh();
}, 30000);
refresh();
