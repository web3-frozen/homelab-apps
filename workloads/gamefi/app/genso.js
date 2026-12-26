const labels = {
  18: "魔眼結晶",
  19: "硬磁礦",
  20: "硬磁結晶",
  42: "金色鳥嘴",
  57: "雪怪毛皮",
  88: "紅色水滴",
  89: "黃色水滴",
  90: "藍色水滴",
  91: "綠色水滴",
  93: "赤之牙",
  95: "青之牙",
  99: "赤之魔石",
  123: "地龍召喚石的碎片",
  124: "水龍召喚石的碎片",
  125: "火龍召喚石的碎片",
  126: "風龍召喚石的碎片",
  127: "闇龍召喚石的碎片",
};
const picks = [57, 125, 89, 127, 88, 91];
const sides = { bid: "接收購單", sale: "掛單賣出" };
const price = (r) => r.micro / 1e6 / r.qty;
const qty = (rows) => rows.reduce((s, r) => s + r.qty, 0);
const amount = (rows) => rows.reduce((s, r) => s + r.micro, 0) / 1e6;
const buyers = (rows) => new Set(rows.map((r) => r.buyer)).size;
const quoteLifetime = 24 * 3600000;
export function usableHkd(quote, now = Date.now()) {
  return quote && Number.isSafeInteger(quote.at) &&
      quote.at >= now - quoteLifetime && quote.at <= now + 60000 &&
      Number.isFinite(quote.hkd) && quote.hkd > 0 && quote.hkd < 100
    ? quote.hkd
    : null;
}

export function summarize(trades, median) {
  const groups = new Map();
  for (const r of trades) {
    if (!groups.has(r.item)) groups.set(r.item, []);
    groups.get(r.item).push(r);
  }
  return [...groups].map(([id, rows]) => {
    const x = {
      id,
      rows,
      qty: qty(rows),
      buyers: buyers(rows),
      volume: amount(rows),
    };
    for (const side of Object.keys(sides)) {
      const match = rows.filter((r) => r.side === side);
      x[side] = {
        n: match.length,
        price: median(match.map(price)),
        buyers: buyers(match),
      };
    }
    return x;
  });
}

// Never turn an unknown cost, FX rate, or missing buy order into a zero.
export function estimate({ unit, hkd, count, fee, perDollar, other, minutes }) {
  const deposit = count !== null && fee !== null ? count * fee : null;
  const afterMarket = unit !== null && hkd !== null ? unit * 0.9 * hkd : null;
  const limit = afterMarket !== null && fee !== null && perDollar > 0
    ? afterMarket - fee * hkd / perDollar
    : null;
  const net = limit !== null && count !== null && other !== null
    ? limit * count - other
    : null;
  const hourly = net !== null && minutes > 0 ? net * 60 / minutes : null;
  return { deposit, afterMarket, limit, net, hourly };
}

const explorer = "https://polygonscan.com/tx/";
const hkt = (stamp) =>
  new Date(stamp + 8 * 3600000).toISOString().slice(0, 19).replace("T", " ");
export function tradesCsv(rows, names) {
  // Names are from the fixed local catalogue. Never export recipient identifiers.
  const lines = [[
    "香港時間",
    "編號",
    "英文名",
    "成交方式",
    "件數",
    "整筆 USDT",
    "每件 USDT",
    "PolygonScan",
    "事件序號",
  ]];
  for (const r of rows) {
    lines.push([
      hkt(r.at),
      r.item,
      names[r.item] ?? "",
      sides[r.side],
      r.qty,
      r.micro / 1e6,
      price(r),
      explorer + r.tx,
      r.log,
    ]);
  }
  return "\uFEFF" +
    lines.map((row) =>
      row.map((value) => '"' + String(value).replaceAll('"', '""') + '"').join(
        ",",
      )
    ).join("\r\n");
}

export function mountGenso({ $, fmt, el, link, when, median, tile }) {
  let data, hours = 72, groups = [], page = 0, selected, side;
  const perPage = 10;
  const num = (n) => n.toLocaleString("zh-HK", { maximumFractionDigits: 9 });
  const usd = (n) => n === null ? "—" : num(n);
  const cash = (n) =>
    n === null ? "—" : (n < 0 ? "−" : "") +
      "HK$" + fmt(Math.abs(n), Math.abs(n) < 0.1 && n !== 0 ? 5 : 2);
  const name = (id) => labels[id] || data.names[id] || "物品 #" + id;
  const label = (id) =>
    labels[id] && data.names[id] ? data.names[id] : "#" + id;
  const rate = () => usableHkd(data.rate);
  const preferredSide = new Map(), costs = new Map();
  function button(text, pressed, action) {
    const b = el("button", text, "filter");
    b.type = "button";
    b.setAttribute("aria-pressed", String(pressed));
    b.addEventListener("click", action);
    return b;
  }
  function table(titles) {
    const node = el("table"), row = el("tr");
    for (const title of titles) row.append(el("th", title));
    node.createTHead().append(row);
    node.createTBody();
    return node;
  }
  function field(key) {
    const node = $(key);
    return node.validity.valid && Number.isFinite(node.valueAsNumber)
      ? node.valueAsNumber
      : null;
  }
  function compute() {
    if (!selected) return;
    const fee = field("gFee"), count = field("gQty"), other = field("gCost");
    const { deposit, afterMarket, limit, net, hourly } = estimate({
      unit: selected[side].price,
      hkd: rate(),
      count,
      fee,
      other,
      perDollar: field("gRate"),
      minutes: field("gMinutes"),
    });
    $("gLimit").textContent = cash(limit ?? afterMarket);
    $("gLimitLabel").textContent = limit === null
      ? "每件扣市場費後估值 · 未扣寄放費"
      : limit < 0
      ? "單計市場及寄放費已虧損 · 每件"
      : "每件最多可再承受的成本";
    $("gDeduct").textContent = !selected[side].n
      ? "這段時間沒有這類成交，請改選另一種方式或時間。"
      : rate() === null
      ? "未有有效匯率，暫停港幣試算。"
      : limit === null
      ? "請填寫寄放費和有效的 R 購買價。"
      : "每件扣市場費後 " + cash(afterMarket) + "，再扣寄放費 " +
        cash(afterMarket - limit);
    $("gDeposit").textContent = deposit === null ? "—" : num(deposit) + " R";
    $("gNet").textContent = net === null ? "待補成本" : cash(net);
    $("gHourly").textContent = hourly === null ? "待補資料" : cash(hourly);
    $("gHourly").classList.toggle("loss", hourly !== null && hourly < 0);
    $("gNet").classList.toggle("loss", net !== null && net < 0);
    $("gLimit").classList.toggle("loss", limit !== null && limit < 0);
  }
  function showSides() {
    $("gSides").replaceChildren(
      ...Object.entries(sides).map(([key, title]) => {
        const q = selected[key];
        const b = button(title, side === key, () => {
          side = key;
          preferredSide.set(selected.id, side);
          showSides();
          $("gSides").querySelector('[aria-pressed="true"]').focus({
            preventScroll: true,
          });
          compute();
        });
        b.disabled = !q.n;
        b.append(
          el("strong", q.n ? usd(q.price) + " USDT" : "未見成交"),
          el("small", num(q.n) + " 筆 · " + num(q.buyers) + " 個地址"),
        );
        return b;
      }),
    );
  }
  function showLog() {
    const { rows, id } = selected;
    const pages = Math.max(1, Math.ceil(rows.length / perPage));
    page = Math.min(page, pages - 1);
    $("gLogTitle").textContent = name(id) + " · 逐筆成交";
    const list = table([
      "香港時間",
      "成交方式",
      "件數",
      "整筆 USDT",
      "每件 USDT",
      "鏈上紀錄",
    ]);
    for (const r of rows.slice(page * perPage, (page + 1) * perPage)) {
      const tr = el("tr"), source = el("td");
      source.append(link(explorer + r.tx, r.tx.slice(0, 8) + "…"));
      tr.append(
        el("td", when(r.at) + hkt(r.at).slice(-3)),
        el("td", sides[r.side]),
        el("td", num(r.qty)),
        el("td", usd(r.micro / 1e6)),
        el("td", usd(price(r))),
        source,
      );
      list.tBodies[0].append(tr);
    }
    $("gTrades").replaceChildren(
      rows.length ? list : el("p", "此時段沒有這件物品的成交。", "empty"),
    );
    $("gDownload").disabled = !rows.length;
    $("gPage").textContent = "第 " + (page + 1) + " / " + pages + " 頁 · 共 " +
      rows.length + " 筆";
    $("gPrev").disabled = page === 0;
    $("gNext").disabled = page === pages - 1;
    $("gDownload").textContent = "下載此物品 " + hours + " 小時 CSV";
  }
  function choose(id, updateUrl = true) {
    const chosen = groups.find((g) => g.id === id);
    if (!chosen) return;
    if (updateUrl) history.replaceState(null, "", "#" + id);
    const changed = selected?.id !== id;
    selected = chosen;
    side = preferredSide.get(id) ?? (chosen.bid.n ? "bid" : "sale");
    const observed = id === 125 || id === 89;
    if (changed) {
      page = 0;
      const saved = costs.get(id);
      $("gFee").value = saved?.fee ?? (observed ? "10" : "");
      $("gCost").value = saved?.other ?? "";
      $("gQty").value = saved?.qty ?? "1";
      $("gMinutes").value = saved?.minutes ?? "";
    }
    $("gName").textContent = name(id);
    $("gCaption").textContent = label(id) + " · " + num(chosen.qty) + " 件 · " +
      num(chosen.buyers) + " 個收貨地址 · 最近 " + when(chosen.rows[0]?.at);
    $("gFeeNote").textContent = observed
      ? "寄放畫面標示每件 10 R，請以你實際選取的數量與費用為準。"
      : "未核實這件物品的寄放費，請按遊戲畫面填入實際每件費用。";
    showSides();
    compute();
    showLog();
    for (const node of document.querySelectorAll("[data-genso]")) {
      node.setAttribute(
        "aria-pressed",
        String(node.dataset.genso === String(id)),
      );
    }
  }
  function selector(id, title) {
    const b = button(title, id === selected?.id, () => choose(id));
    b.dataset.genso = String(id);
    return b;
  }
  function showList() {
    const q = $("gSearch").value.trim().toLowerCase();
    const sort = $("gSort").value;
    const score = (g) =>
      ({
        count: g.rows.length,
        volume: g.volume,
        price: g.bid.price ?? -1,
        buyers: g.buyers,
        recent: g.rows[0].at,
      })[sort];
    const visible = groups.filter((g) =>
      g.rows.length &&
      [name(g.id), label(g.id), "#" + g.id].some((s) =>
        s.toLowerCase().includes(q)
      )
    ).sort((a, b) => score(b) - score(a) || a.id - b.id);
    $("gFound").textContent = "顯示 " + visible.length + " / " +
      groups.filter((g) => g.rows.length).length + " 種 · 每件估值";
    function quote(value) {
      if (value === null) return el("td", "—");
      const cell = el("td", rate() === null ? "—" : cash(value * rate() * .9));
      cell.append(el("small", usd(value) + " USDT"));
      return cell;
    }
    const list = table([
      "選擇物品",
      "接收購單",
      "掛單賣出",
      "筆數 / 件數",
      "地址",
    ]);
    for (const g of visible) {
      const row = el("tr"), cell = el("td"), b = selector(g.id, name(g.id));
      b.append(el("small", label(g.id)));
      cell.append(b);
      row.append(
        cell,
        quote(g.bid.price),
        quote(g.sale.price),
        el("td", num(g.rows.length) + " / " + num(g.qty)),
        el("td", num(g.buyers)),
      );
      list.tBodies[0].append(row);
    }
    $("gList").replaceChildren(
      visible.length ? list : el("p", "找不到相符的已成交物品。", "empty"),
    );
  }
  function show() {
    const rows = data.rows.filter((r) => r.at > data.at - hours * 3600000);
    groups = summarize(rows, median);
    $("gMetrics").replaceChildren(
      tile(
        hours + " 小時成交",
        num(rows.length) + " 筆",
        num(groups.length) + " 種物品",
      ),
      tile("總成交額 · USDT", fmt(amount(rows)), "整筆總價合計，未扣費"),
      tile(
        "接收購單",
        num(rows.filter((r) => r.side === "bid").length) + " 筆",
        "只計已完成的交易",
      ),
      tile(
        "每 1 USDT",
        cash(rate()),
        rate() !== null ? "匯率 " + when(data.rate.at) : "未有有效匯率",
      ),
    );
    for (const h of [24, 72]) {
      $("g" + h).setAttribute("aria-pressed", String(hours === h));
    }
    const wanted = /^#[1-9]\d{0,5}$/.test(location.hash)
      ? Number(location.hash.slice(1))
      : 57;
    // Keep an explicit selection when its last trade rolls out of the window.
    // A calculation should never silently start pricing another item.
    for (const id of new Set([...picks, wanted])) {
      if (id && !groups.some((g) => g.id === id)) {
        const empty = { n: 0, buyers: 0, price: null };
        groups.push({
          id,
          rows: [],
          qty: 0,
          buyers: 0,
          volume: 0,
          bid: empty,
          sale: empty,
        });
      }
    }
    $("gPicks").replaceChildren(...picks.map((id) => selector(id, name(id))));
    $("genso").hidden = false;
    choose(wanted, false);
    showList();
  }
  globalThis.addEventListener("hashchange", () => {
    if (data) show();
  });
  for (const h of [24, 72]) {
    $("g" + h).addEventListener("click", () => {
      hours = h;
      page = 0;
      show();
    });
  }
  $("gSearch").addEventListener("input", showList);
  $("gSort").addEventListener("change", showList);
  for (const key of ["gQty", "gFee", "gRate", "gCost", "gMinutes"]) {
    $(key).addEventListener("input", () => {
      costs.set(selected.id, {
        fee: $("gFee").value,
        other: $("gCost").value,
        qty: $("gQty").value,
        minutes: $("gMinutes").value,
      });
      compute();
    });
  }
  $("gPrev").addEventListener("click", () => {
    page--;
    showLog();
  });
  $("gNext").addEventListener("click", () => {
    page++;
    showLog();
  });
  $("gDownload").addEventListener("click", () => {
    const blob = new Blob([tradesCsv(selected.rows, data.names)], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = el("a");
    a.href = url;
    a.download = "genso-" + selected.id + "-" + hours + "h-" + data.through +
      ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  });
  // An open page may outlive the quote even if the API stops responding.
  let expiry;
  function expireQuote() {
    clearTimeout(expiry);
    if (!data?.rate) return;
    if (rate() === null) {
      data = { ...data, rate: null };
      show();
      return;
    }
    expiry = setTimeout(
      expireQuote,
      data.rate.at + quoteLifetime - Date.now() + 1,
    );
  }
  document.addEventListener("visibilitychange", expireQuote);
  globalThis.addEventListener("pageshow", expireQuote);
  return {
    draw(value) {
      data = value;
      show();
      expireQuote();
    },
    expireQuote,
  };
}
