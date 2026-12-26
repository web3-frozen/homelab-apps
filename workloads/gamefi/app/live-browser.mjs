// Fixed listing URLs. Only validated numeric IDs can select a detail page.
import { inspectPage, isolatedPage, openPage } from "./8591-browser.mjs";
import { offers, target } from "./collect8591.ts";
import { games } from "./data.ts";
import { kirinProof, kirinQuote, parseHK, parseTW } from "./supplement.ts";

export const lists = {
  kirinHK: "https://www.8591.com.hk/mall/list/12?s=96&t=1",
  kirin: "https://www.8591.com.tw/v3/mall/list/346?searchType=0",
  tgm: games.tgm.market,
  poe: "https://www.8591.com.hk/mall/list/14665?t=1",
  ro: games.ro.market,
  artale: games.artale.market,
  msu: "https://www.8591.com.tw/v3/mall/list/64261?searchType=0",
  yanyun: "https://www.8591.com.tw/v3/mall/list/59545",
};

export async function inspectHK(page) {
  return await page.evaluate(() => {
    const txt = (el) => el?.innerText?.trim() ?? "";
    return [...document.querySelectorAll("ul.list-data>li.ld-item>a")].filter(
      (e) => e.getBoundingClientRect().height > 0,
    ).slice(0, 61).map((e) => ({
      id: e.origin === "https://www.8591.com.hk"
        ? e.pathname.match(/^\/mall\/detail\/(\d+)$/)?.[1] ?? ""
        : "",
      tags: [...e.querySelectorAll(".desc-item")].slice(0, 4).map((t) =>
        txt(t).slice(0, 80)
      ),
      title: txt(e.querySelector(".mall-title")).slice(0, 180),
      price: txt(e.querySelector(".price")).slice(0, 24),
      origin: [...e.querySelectorAll("span,em,i,b")].some((el) =>
          !el.closest(".mall-title") &&
          ["台灣商品", "臺灣商品"].includes(txt(el))
        )
        ? "tw"
        : [...e.querySelectorAll("span,em,i,b")].some((el) =>
            !el.closest(".mall-title") && txt(el) === "香港商品"
          )
        ? "hk"
        : "unknown",
      age: txt(e.querySelector(".desc .ml10.fc3")).slice(0, 12),
    }));
  });
}
async function load(browser, url, stopped, read) {
  const host = new URL(url).hostname.endsWith(".hk") ? "hk" : "tw";
  if (stopped.has(host)) throw new Error("paused");
  const page = await isolatedPage(browser);
  try {
    try {
      await openPage(page, url);
    } catch (e) {
      if (/HTTP (401|403|429|451)/.test(e.message)) stopped.add(host);
      throw e;
    }
    const blocked = await page.evaluate(() =>
      /請完成驗證|安全驗證|Access denied|Just a moment|captcha|驗證您的身份|操作過於頻繁/i
        .test(document.body.innerText)
    );
    if (blocked) {
      stopped.add(host);
      throw new Error("paused");
    }
    return await read(page);
  } finally {
    await page.context().close();
  }
}
export async function inspectKirinLot(page) {
  const values = await page.evaluate(() => {
    const text = (el) => el?.innerText?.trim() ?? "";
    if (
      !text(document.querySelector(".com-breadcrumb")).includes("麒麟") ||
      /已下架|已售完|已售罄|商品已結束|商品不存在|此商品已出售/.test(
        text(document.body),
      )
    ) return null;
    const fields = [...document.querySelectorAll(".price-wp .price .line")]
      .filter((el) => el.getBoundingClientRect().height > 0);
    const field = (key) => {
      const nodes = fields.filter((el) =>
        text(el.querySelector(".name")).replace(/\s/g, "").startsWith(key)
      );
      return nodes.length === 1 ? text(nodes[0].querySelector(".val")) : "";
    };
    return [
      field("單件價格"),
      field("每件商品含"),
      [...document.querySelectorAll("a.tw-mall-tip")].some((el) =>
        /^(?:台灣商品|臺灣商品)$/.test(text(el))
      ),
    ];
  });
  return values ? kirinProof(...values) : null;
}
async function checkKirinHK(browser, items, stopped) {
  const used = new Set();
  let missed = false;
  for (const item of items) {
    if (
      !/^[1-9]\d{6,11}$/.test(item.id) || used.has(item.id) ||
      item.tags.map((x) => x.trim()).join("/") !== "巨商/麒麟/遊戲幣" ||
      !/^(?:\d{1,2}(?:秒|分鐘|小時|天|日)|[1-3]週)前$/.test(item.age) ||
      !item.title.includes("億金")
    ) continue;
    if (used.size >= 3) {
      missed = true;
      continue;
    }
    used.add(item.id);
    try {
      item.proof = await load(
        browser,
        "https://www.8591.com.hk/mall/detail/" + item.id,
        stopped,
        inspectKirinLot,
      );
    } catch (error) {
      if (stopped.has("hk")) throw error;
      item.proof = null;
    }
    if (!item.proof) {
      // A stale or inconsistent product detail cannot support the median.
      item.title = "";
      missed = true;
    }
  }
  return missed;
}
async function kirinTW(browser, url, stopped) {
  const first = ["2421190741", "2412206201", "2412952202"];
  const matched = new Map();
  let seen = 0, partial = false;
  try {
    const list = await load(
      browser,
      url,
      stopped,
      (page) => inspectPage(page, {}),
    );
    if (!list.length || list.length > 60) throw new Error("list");
    seen = list.length;
    for (const entry of list) {
      const quote = kirinQuote(entry, false);
      if (quote) matched.set(quote.id, quote);
    }
    if (!matched.size) partial = true;
  } catch (e) {
    if (stopped.has("tw")) throw e;
    partial = true;
  }
  const sample = matched.size
    ? [...new Set([...first.filter((x) => matched.has(x)), ...matched.keys()])]
      .slice(0, 3)
    : first;
  for (const id of sample) {
    try {
      const rows = await load(
        browser,
        "https://m.8591.com.tw/v3/mall/detail/" + id,
        stopped,
        (page) => inspectPage(page, { id }),
      );
      const q = rows.length === 1 && kirinQuote(rows[0], true);
      if (q && q.id === id) matched.set(id, q);
      else partial = true;
    } catch (e) {
      if (stopped.has("tw")) throw e;
      partial = true;
    }
  }
  if (!matched.size) throw new Error("no confirmed lots");
  return { data: { seen, service: 0, rows: [...matched.values()] }, partial };
}
export async function batch(browser) {
  const stopped = new Set(), pages = [], extra = {}, status = {};
  for (const [game, url] of Object.entries(lists)) {
    const host = url.includes(".com.hk/") ? "hk" : "tw";
    try {
      if (host === "hk") {
        const items = await load(browser, url, stopped, inspectHK);
        if (game === "kirinHK" && await checkKirinHK(browser, items, stopped)) {
          status[game] = "partial";
        }
        extra[game] = parseHK(game, items);
      } else if (game === "kirin") {
        const { data, partial } = await kirinTW(browser, url, stopped);
        extra[game] = data;
        if (partial) status[game] = "partial";
      } else if (game === "msu" || game === "yanyun") {
        extra[game] = await load(browser, url, stopped, async (page) => {
          const correct = await page.evaluate(
            (g) =>
              (g === "msu" ? /楓之谷\s*N/i : /燕雲十六聲/).test(document.title),
            game,
          );
          if (!correct) throw new Error("section");
          const rows = await inspectPage(page, {});
          const empty = await page.evaluate(() =>
            /很抱歉，無法找到相關商品|沒有符合.*商品|沒有找到.*商品/.test(
              document.body.innerText,
            )
          );
          return parseTW(game, rows, empty);
        });
      } else {
        const get = async (args) => {
          const source = target(args);
          const rows = await load(
            browser,
            source.url,
            stopped,
            (page) => inspectPage(page, source),
          );
          const entries = offers(source, rows, new Date().toISOString());
          pages.push({ args, seen: rows.length, entries });
          return entries;
        };
        const preferred = game === "artale"
          ? ["2416542950", "2412145279", "2419871493"]
          : ["2411719040", "2417763474", "2421155026"];
        let sample = preferred;
        let listRead = false;
        try {
          const items = await get([game]);
          const ids = items.map((x) => x.id.slice(7));
          sample = [
            ...new Set([...preferred.filter((id) => ids.includes(id)), ...ids]),
          ].slice(0, 3);
          listRead = true;
        } catch (e) {
          // A missing list does not invalidate previously verified product IDs.
          // Never continue after a denied or challenged request.
          if (stopped.has(host)) throw e;
        }
        let missed = 0;
        for (const id of sample) {
          try {
            await get([game, id]);
          } catch {
            missed++;
          }
          if (stopped.has(host)) break;
        }
        if (stopped.has(host)) status[game] = "blocked";
        else if (!listRead && missed === sample.length) status[game] = "failed";
        else if (!listRead || missed) status[game] = "partial";
      }
      if (extra[game]) extra[game].at = Date.now();
      status[game] ??= "ok";
    } catch {
      status[game] = stopped.has(host) ? "blocked" : "failed";
    }
  }
  return { pages, extra, status };
}
